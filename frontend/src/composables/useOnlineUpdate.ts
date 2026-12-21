/** 桌面端在线更新（检查 / 下载 / 轮询进度 / 重试 / 重启生效）。 */
import { onBeforeUnmount, ref } from 'vue'
import {
  applyUpdate,
  checkUpdate,
  downloadUpdate,
  getUpdateState,
  type UpdateInfo,
} from '../api'

export function useOnlineUpdate() {
  const updateInfo = ref<UpdateInfo | null>(null)
  const updateOpen = ref(false)
  const updateStatus = ref<'idle' | 'downloading' | 'ready' | 'failed'>('idle')
  const updateProgress = ref(0)
  const updateError = ref('')
  const applying = ref(false)
  let updateTimer = 0

  async function probeUpdate(): Promise<void> {
    try {
      const info = await checkUpdate()
      if (info.ok && info.has_update) updateInfo.value = info
    } catch {
      /* 检查失败不打扰用户 */
    }
  }

  function stopUpdateTimer(): void {
    if (updateTimer) {
      window.clearInterval(updateTimer)
      updateTimer = 0
    }
  }

  async function startUpdate(): Promise<void> {
    const pkg = updateInfo.value?.package
    updateOpen.value = true
    updateError.value = ''
    if (!pkg?.url) {
      updateStatus.value = 'failed'
      updateError.value = '更新清单里没有下载地址，请手动下载'
      return
    }
    if (updateStatus.value === 'downloading') return
    stopUpdateTimer()
    applying.value = false
    try {
      updateStatus.value = 'downloading'
      updateProgress.value = 0
      await downloadUpdate(pkg)
      let pollFails = 0
      updateTimer = window.setInterval(async () => {
        try {
          const st = await getUpdateState()
          pollFails = 0
          updateProgress.value = st.progress
          if (st.status === 'ready' || st.status === 'failed') {
            stopUpdateTimer()
            updateStatus.value = st.status
            updateError.value = st.error
          }
        } catch {
          // 进度接口偶发失败不能让状态永远停在「正在下载…」
          pollFails += 1
          if (pollFails >= 5) {
            stopUpdateTimer()
            updateStatus.value = 'failed'
            updateError.value = '读取更新进度失败，请重试'
          }
        }
      }, 400)
    } catch (e) {
      updateStatus.value = 'failed'
      updateError.value = e instanceof Error ? e.message : String(e)
    }
  }

  function retryUpdate(): void {
    if (updateStatus.value === 'downloading') return
    stopUpdateTimer()
    updateStatus.value = 'idle'
    updateProgress.value = 0
    updateError.value = ''
    startUpdate()
  }

  function dismissUpdate(): void {
    stopUpdateTimer()
    updateOpen.value = false
    updateStatus.value = 'idle'
    updateProgress.value = 0
    updateError.value = ''
    updateInfo.value = null
  }

  async function restartToApply(): Promise<void> {
    applying.value = true
    try {
      await applyUpdate()
    } catch (e) {
      applying.value = false
      updateError.value = e instanceof Error ? e.message : String(e)
    }
  }

  onBeforeUnmount(stopUpdateTimer)

  return {
    updateInfo,
    updateOpen,
    updateStatus,
    updateProgress,
    updateError,
    applying,
    probeUpdate,
    stopUpdateTimer,
    startUpdate,
    retryUpdate,
    dismissUpdate,
    restartToApply,
  }
}
