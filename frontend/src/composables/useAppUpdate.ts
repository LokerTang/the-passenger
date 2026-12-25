/**
 * Android 应用内更新：静默检查、下载进度、安装权限引导。
 *
 * 「有新版本」只在首页入口亮一个小标，不强制弹窗；用户点开后确认下载，
 * 下载完成由原生插件校验 sha256 并拉起系统安装器（最后一步「安装」由用户确认）。
 */
import { onBeforeUnmount, ref } from 'vue'
import {
  AppUpdater,
  androidPackageSources,
  evaluateAppUpdate,
  fetchVersionManifest,
  getInstalledAppInfo,
  versionSources,
  type AppUpdateState,
  type VersionManifest,
} from '../appUpdate'
import { isNativeApp } from '../platform'

// 每 12 小时最多静默联网检查一次；应用发版频率不高，不想每次启动都打网络
const CHECK_INTERVAL_MS = 12 * 3600 * 1000
const CHECKED_AT_KEY = 'tp.appCheckedAt'
const CACHED_MANIFEST_KEY = 'tp.appManifest'

function readCache<T>(key: string): T | null {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : null
  } catch {
    return null
  }
}

function writeCache(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* 无痕模式写不进去不影响检查 */
  }
}

function readCheckedAt(): number {
  try {
    return parseInt(localStorage.getItem(CHECKED_AT_KEY) || '0', 10) || 0
  } catch {
    return 0
  }
}

function markChecked(): void {
  try {
    localStorage.setItem(CHECKED_AT_KEY, String(Date.now()))
  } catch {
    /* ignore */
  }
}

export type AppUpdateStatus = 'idle' | 'checking' | 'downloading' | 'installing' | 'need-permission' | 'failed'

export function useAppUpdate() {
  const appSheetOpen = ref(false)
  const appInfo = ref<AppUpdateState | null>(null)
  const appHasUpdate = ref(false)
  const appChecking = ref(false)
  const appDownloading = ref(false)
  const appProgress = ref(0)
  const appLoaded = ref(0)
  const appTotal = ref(0)
  const appStatus = ref<AppUpdateStatus>('idle')
  const appError = ref('')
  const appNotice = ref('')
  const appPermissionAllowed = ref(true)
  const appCurrentVersion = ref(__APP_VERSION__)

  const native = isNativeApp()
  let progressHandle: { remove: () => Promise<void> } | null = null

  if (native) {
    AppUpdater.getInfo()
      .then((info) => {
        if (info?.versionName) appCurrentVersion.value = info.versionName
      })
      .catch(() => {})
  }

  async function refreshInstallPermission(): Promise<void> {
    if (!native) return
    try {
      const res = await AppUpdater.canInstall()
      appPermissionAllowed.value = !!res?.allowed
    } catch {
      // 老系统（Android 7 及以下）没有未知来源开关，按允许处理
      appPermissionAllowed.value = true
    }
  }

  function applyState(state: AppUpdateState): void {
    appInfo.value = state
    appHasUpdate.value = !!state.hasUpdate
    appCurrentVersion.value = state.currentVersion || appCurrentVersion.value
    if (!state.ok && state.error) appError.value = state.error
  }

  /**
   * 静默检查应用更新：先看 12 小时缓存清单，避免每次启动都联网；
   * force=true 时（用户主动打开/点检查）跳过节流直接拉最新清单。
   */
  async function probeAppUpdate(force = false): Promise<void> {
    if (!native || appChecking.value || appDownloading.value) return
    const installed = await getInstalledAppInfo()
    const cached = readCache<VersionManifest>(CACHED_MANIFEST_KEY)
    if (!force && cached && Date.now() - readCheckedAt() < CHECK_INTERVAL_MS) {
      applyState(evaluateAppUpdate(installed, cached))
      return
    }
    appChecking.value = true
    if (force) {
      appError.value = ''
      appNotice.value = ''
      appStatus.value = 'idle'
    }
    try {
      const manifest = await fetchVersionManifest(versionSources(true))
      writeCache(CACHED_MANIFEST_KEY, manifest)
      markChecked()
      const state = evaluateAppUpdate(installed, manifest)
      applyState(state)
      if (!force) {
        // 静默检查只负责点亮红点，不打扰用户；清单异常也不弹错
        if (state.error) appError.value = ''
      }
    } catch (e: any) {
      if (force) {
        appStatus.value = 'failed'
        appError.value = e?.message || '检查应用更新失败'
      }
    } finally {
      appChecking.value = false
    }
  }

  async function openAppSheet(): Promise<void> {
    appSheetOpen.value = true
    appError.value = ''
    appNotice.value = ''
    if (appStatus.value === 'failed') appStatus.value = 'idle'
    await refreshInstallPermission()
    await probeAppUpdate(true)
  }

  function closeAppSheet(): void {
    appSheetOpen.value = false
  }

  async function ensureProgressListener(): Promise<void> {
    if (progressHandle) return
    progressHandle = await AppUpdater.addListener('downloadProgress', (d) => {
      appLoaded.value = d.loaded || 0
      appTotal.value = d.total > 0 ? d.total : appTotal.value
      if (d.total > 0) appProgress.value = Math.min(1, d.loaded / d.total)
    })
  }

  async function doAppUpdate(): Promise<void> {
    const apk = appInfo.value?.apk
    if (!native || !apk || appDownloading.value) return
    appError.value = ''
    appNotice.value = ''
    appStatus.value = 'idle'
    try {
      await refreshInstallPermission()
      if (!appPermissionAllowed.value) {
        appStatus.value = 'need-permission'
        appNotice.value = '请允许本应用「安装未知应用」，返回后再点“继续更新”。'
        await AppUpdater.openInstallPermissionSettings()
        return
      }
      await ensureProgressListener()
      appDownloading.value = true
      appStatus.value = 'downloading'
      appProgress.value = 0
      appLoaded.value = 0
      appTotal.value = apk.size || 0
      const res = await AppUpdater.downloadAndInstall({
        urls: androidPackageSources(apk),
        sha256: apk.sha256 || '',
        fileName: apk.name || `ThePassenger-v${appInfo.value?.latest || 'new'}-android.apk`,
      })
      if (res?.status === 'need_permission') {
        appStatus.value = 'need-permission'
        appNotice.value = '请允许本应用「安装未知应用」后，再点“继续更新”。'
        return
      }
      if (res?.status === 'failed') {
        throw new Error(res.error || '更新包下载失败')
      }
      appStatus.value = 'installing'
      appProgress.value = 1
      appNotice.value = '安装包已下载并通过校验，请在系统安装器里点「安装」完成更新。'
    } catch (e: any) {
      appStatus.value = 'failed'
      appError.value = e?.message || '应用更新失败'
    } finally {
      appDownloading.value = false
    }
  }

  async function checkAppUpdateManually(): Promise<void> {
    await probeAppUpdate(true)
    if (appInfo.value?.ok && !appInfo.value.hasUpdate) {
      appNotice.value = `当前已是最新版本 v${appInfo.value.currentVersion}`
    }
  }

  function onVisible(): void {
    if (typeof document === 'undefined' || document.hidden) return
    refreshInstallPermission()
    // 从系统安装器返回：允许再次操作（用户可能取消了安装，不能把按钮永久锁死）
    if (appStatus.value === 'installing') {
      appStatus.value = 'idle'
      appNotice.value = '若系统安装器没有完成安装，可再次点击“下载并更新”。'
    }
  }
  if (native && typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisible)
  }

  onBeforeUnmount(() => {
    if (native && typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', onVisible)
    }
    progressHandle?.remove?.().catch(() => {})
    progressHandle = null
  })

  return {
    appSheetOpen,
    appInfo,
    appHasUpdate,
    appChecking,
    appDownloading,
    appProgress,
    appLoaded,
    appTotal,
    appStatus,
    appError,
    appNotice,
    appPermissionAllowed,
    appCurrentVersion,
    probeAppUpdate,
    openAppSheet,
    closeAppSheet,
    doAppUpdate,
    checkAppUpdateManually,
    refreshInstallPermission,
  }
}
