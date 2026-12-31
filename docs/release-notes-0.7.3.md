### 这一版改了什么

#### 修复：发版后数据调度连续空转（发布构建不再改写工作目录的 static-data）

- 之前 `publish_data.py` / `release_all.py` 的第 4、5 步会拿已发布整包
  `release/mobile-data.json` **回填** `frontend/public/static-data` 再构建 PWA。
  这个目录同时也是数据调度器 `build_queue.freshness()` 判断城市新旧的依据：
  一发版就把工作目录里的参考日期打回旧包，调度器以为那几座城「滞后 5–6 天」
  而选中它们，可库里 `reach_cache` 是当天刚抓的 → 每轮 0 请求、还不导出，
  于是 12-31 连续 4 轮空转（v0.7.1 / v0.7.2 各触发一次）。
- 现在构建发布包时改为**搭一个临时 public 目录**：复制 `frontend/public`、
  只把里面的 `static-data` 换成已发布整包，再用 `TP_PUBLIC_DIR` 让 vite 以它
  为 publicDir。构建产物与之前完全一致（PWA 里仍是已发布数据），但
  `frontend/public/static-data` 一个字节都不动，调度器看到的永远是真实新鲜度。
- Android APK 的构建（`release_all.py` 第 3 步）同样改用这个临时目录，避免
  未发布数据被烤进安装包；临时目录用完即删（`frontend/.publish-public/`）。
- 新增 2 条单元测试：发布构建不改工作目录 `static-data`、`TP_PUBLIC_DIR` 注入。

#### 数据与调度

- 离线数据保持 **35 城 / 9834 站**（数据版本 `202612310936`），桌面离线快照
  `202612310952`；分层 SLA 5 / 7 / 10 / 13 天不变。

### 下载与更新

- Android：`ThePassenger-v0.7.3-android.apk`（`versionCode 730`，debug 签名，安装需允许「未知来源」）。
  装过 v0.6.5 及以后版本的用户，可以直接在应用内「应用版本」里检查并升级。
- Windows：`ThePassenger-v0.7.3-win64.zip`（约 22 MB；首次启动会后台下载约 3 MB 离线快照）
- 网页版 PWA：微信扫描下方二维码打开（微信里点右上角「在浏览器中打开」，再用 Safari「添加到主屏幕」）

<img src="qr-link.png" width="240" alt="网页版 PWA 二维码" />
