package com.loker2077.thepassenger;

import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;

import androidx.core.content.FileProvider;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;

/**
 * 应用内更新原生桥：读取本机版本、检查未知来源安装权限、下载 APK 并校验 SHA-256，
 * 最后通过 FileProvider 拉起系统安装器。
 *
 * Android 不允许普通应用静默装包，最终「安装」确认必须由用户点；首次安装未知来源
 * 应用需要用户先去系统设置里允许本应用。
 */
@CapacitorPlugin(name = "AppUpdater")
public class AppUpdaterPlugin extends Plugin {

    @PluginMethod
    public void getInfo(PluginCall call) {
        try {
            Context ctx = getContext();
            PackageInfo info = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0);
            long code = Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
            JSObject ret = new JSObject();
            ret.put("versionName", info.versionName == null ? "" : info.versionName);
            ret.put("versionCode", code);
            call.resolve(ret);
        } catch (Exception e) {
            call.reject("读取应用版本失败: " + e.getMessage());
        }
    }

    @PluginMethod
    public void canInstall(PluginCall call) {
        boolean allowed = true;
        if (Build.VERSION.SDK_INT >= 26) {
            allowed = getContext().getPackageManager().canRequestPackageInstalls();
        }
        JSObject ret = new JSObject();
        ret.put("allowed", allowed);
        call.resolve(ret);
    }

    @PluginMethod
    public void openInstallPermissionSettings(PluginCall call) {
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                Intent intent = new Intent(
                    Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + getContext().getPackageName())
                );
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                getContext().startActivity(intent);
            }
            call.resolve();
        } catch (Exception e) {
            call.reject("打不开安装权限设置: " + e.getMessage());
        }
    }

    @PluginMethod
    public void downloadAndInstall(PluginCall call) {
        JSArray arr = call.getArray("urls");
        String sha256 = call.getString("sha256", "");
        String fileName = call.getString("fileName", "update.apk");
        if (arr == null || arr.length() == 0) {
            call.reject("缺少安装包下载地址");
            return;
        }
        if (Build.VERSION.SDK_INT >= 26 && !getContext().getPackageManager().canRequestPackageInstalls()) {
            JSObject ret = new JSObject();
            ret.put("status", "need_permission");
            call.resolve(ret);
            return;
        }
        final List<String> urls = new ArrayList<>();
        for (int i = 0; i < arr.length(); i++) {
            String u = arr.optString(i, "");
            if (u != null && !u.isEmpty()) urls.add(u);
        }
        if (urls.isEmpty()) {
            call.reject("缺少安装包下载地址");
            return;
        }
        String safeName = (fileName == null ? "" : fileName).replaceAll("[^A-Za-z0-9._-]", "_");
        if (safeName.isEmpty()) safeName = "update.apk";
        if (!safeName.toLowerCase().endsWith(".apk")) safeName = safeName + ".apk";
        final String targetName = safeName;
        final String expectSha = sha256 == null ? "" : sha256.toLowerCase();

        new Thread(() -> {
            String lastError = "";
            File dir = new File(getContext().getCacheDir(), "updates");
            if (!dir.exists() && !dir.mkdirs()) {
                resolveOnUi(call, failed("无法创建下载目录"));
                return;
            }
            for (String urlStr : urls) {
                File tmp = new File(dir, targetName + ".part");
                File target = new File(dir, targetName);
                HttpURLConnection conn = null;
                try {
                    if (tmp.exists()) tmp.delete();
                    URL url = new URL(urlStr);
                    conn = (HttpURLConnection) url.openConnection();
                    conn.setConnectTimeout(15000);
                    conn.setReadTimeout(60000);
                    conn.setInstanceFollowRedirects(true);
                    conn.setRequestProperty("User-Agent", "ThePassenger-updater");
                    conn.setRequestProperty("Cache-Control", "no-cache");
                    int status = conn.getResponseCode();
                    if (status < 200 || status >= 300) {
                        throw new IllegalStateException("HTTP " + status);
                    }
                    long total = conn.getContentLengthLong();
                    MessageDigest digest = MessageDigest.getInstance("SHA-256");
                    byte[] buf = new byte[64 * 1024];
                    long loaded = 0;
                    long lastEmit = 0;
                    try (
                        InputStream in = new BufferedInputStream(conn.getInputStream());
                        FileOutputStream out = new FileOutputStream(tmp)
                    ) {
                        int n;
                        while ((n = in.read(buf)) > 0) {
                            out.write(buf, 0, n);
                            digest.update(buf, 0, n);
                            loaded += n;
                            long now = System.currentTimeMillis();
                            if (now - lastEmit >= 120) {
                                lastEmit = now;
                                emitProgress(loaded, total);
                            }
                        }
                    }
                    emitProgress(loaded, total);
                    String got = toHex(digest.digest());
                    if (!expectSha.isEmpty() && !got.equalsIgnoreCase(expectSha)) {
                        throw new IllegalStateException("安装包校验失败（可能下载不完整）");
                    }
                    if (target.exists() && !target.delete()) {
                        throw new IllegalStateException("旧安装包无法覆盖");
                    }
                    if (!tmp.renameTo(target)) {
                        throw new IllegalStateException("保存安装包失败");
                    }
                    final File apk = target;
                    getActivity().runOnUiThread(() -> {
                        try {
                            launchInstaller(apk);
                            JSObject ret = new JSObject();
                            ret.put("status", "installing");
                            ret.put("path", apk.getAbsolutePath());
                            call.resolve(ret);
                        } catch (Exception e) {
                            call.resolve(failed("无法打开系统安装器：" + e.getMessage()));
                        }
                    });
                    return;
                } catch (Exception e) {
                    lastError = e.getMessage() == null ? e.toString() : e.getMessage();
                    try {
                        if (conn != null) conn.disconnect();
                    } catch (Exception ignored) {
                        // ignore
                    }
                    if (tmp.exists()) {
                        // noinspection ResultOfMethodCallIgnored
                        tmp.delete();
                    }
                }
            }
            resolveOnUi(call, failed(lastError.isEmpty() ? "更新包下载失败" : lastError));
        }).start();
    }

    private JSObject failed(String message) {
        JSObject ret = new JSObject();
        ret.put("status", "failed");
        ret.put("error", message);
        return ret;
    }

    private void resolveOnUi(PluginCall call, JSObject result) {
        getActivity().runOnUiThread(() -> call.resolve(result));
    }

    private void emitProgress(long loaded, long total) {
        JSObject data = new JSObject();
        data.put("loaded", loaded);
        data.put("total", total > 0 ? total : 0);
        getActivity().runOnUiThread(() -> notifyListeners("downloadProgress", data));
    }

    private void launchInstaller(File apk) {
        Context ctx = getContext();
        Uri uri = FileProvider.getUriForFile(ctx, ctx.getPackageName() + ".fileprovider", apk);
        Intent intent = new Intent(Intent.ACTION_VIEW);
        intent.setDataAndType(uri, "application/vnd.android.package-archive");
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
        intent.setClipData(ClipData.newRawUri("apk", uri));
        ctx.startActivity(intent);
    }

    private static String toHex(byte[] bytes) {
        StringBuilder sb = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) {
            String h = Integer.toHexString(0xff & b);
            if (h.length() == 1) sb.append('0');
            sb.append(h);
        }
        return sb.toString();
    }
}
