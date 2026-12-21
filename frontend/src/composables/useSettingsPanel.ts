/** 设置面板：读取/保存配置、清缓存、导出诊断、重启。 */
import { ref, type Ref } from 'vue'
import {
  clearCache,
  exportDiagnostics,
  getSettings,
  restartApp,
  saveSettings,
  type AppSettings,
} from '../api'

export interface SettingsOptions {
  staticMode: boolean
  notice: Ref<string>
  /** 清空缓存后结果需要丢弃 */
  onCacheCleared: () => void
  /** 离线/联网开关热生效后刷新 runtime（天气可用性） */
  onRuntimeRefresh: () => void
}

export function useSettingsPanel(opts: SettingsOptions) {
  const settingsOpen = ref(false)
  const settings = ref<AppSettings | null>(null)
  const settingsError = ref('')
  const dataDirInput = ref('')
  const saving = ref(false)
  const needRestart = ref(false)
  const clearing = ref(false)
  const exporting = ref(false)

  async function openSettings(): Promise<void> {
    settingsOpen.value = true
    settingsError.value = ''
    try {
      const s = await getSettings()
      settings.value = s
      dataDirInput.value = s.data_dir
    } catch (e) {
      settingsError.value = e instanceof Error ? e.message : String(e)
    }
  }

  function closeSettings(): void {
    settingsOpen.value = false
    needRestart.value = false
  }

  async function applySettings(): Promise<void> {
    if (!settings.value) return
    saving.value = true
    settingsError.value = ''
    try {
      const patch: Partial<AppSettings> = {
        auto_update: settings.value.auto_update,
        offline: settings.value.offline,
      }
      if (dataDirInput.value.trim() && dataDirInput.value.trim() !== settings.value.data_dir) {
        patch.data_dir = dataDirInput.value.trim()
      }
      const r = await saveSettings(patch)
      if (r.restart_required) {
        needRestart.value = true
        settingsError.value = ''
      }
      settings.value = await getSettings()
      dataDirInput.value = settings.value.data_dir
      // 离线开关热生效：同步刷新 runtime，否则从离线切回联网后天气仍按“不可用”被跳过
      if (!opts.staticMode) opts.onRuntimeRefresh()
    } catch (e) {
      settingsError.value = e instanceof Error ? e.message : String(e)
    } finally {
      saving.value = false
    }
  }

  async function onClearCache(scope: 'results' | 'all'): Promise<void> {
    clearing.value = true
    settingsError.value = ''
    try {
      const r = await clearCache(scope)
      settings.value = await getSettings()
      opts.notice.value =
        scope === 'all'
          ? `已清空全部缓存（${r.deleted} 条），下次查询需要重新联网搜集`
          : `已清空结果缓存（${r.deleted} 条），时刻表仍保留`
      opts.onCacheCleared()
    } catch (e) {
      settingsError.value = e instanceof Error ? e.message : String(e)
    } finally {
      clearing.value = false
    }
  }

  async function onExportDiagnostics(): Promise<void> {
    exporting.value = true
    settingsError.value = ''
    try {
      const r = await exportDiagnostics()
      opts.notice.value = `诊断文件已保存到 ${r.path}`
    } catch (e) {
      settingsError.value = e instanceof Error ? e.message : String(e)
    } finally {
      exporting.value = false
    }
  }

  async function doRestart(): Promise<void> {
    try {
      await restartApp()
    } catch (e) {
      settingsError.value = e instanceof Error ? e.message : String(e)
    }
  }

  return {
    settingsOpen,
    settings,
    settingsError,
    dataDirInput,
    saving,
    needRestart,
    clearing,
    exporting,
    openSettings,
    closeSettings,
    applySettings,
    onClearCache,
    onExportDiagnostics,
    doRestart,
  }
}
