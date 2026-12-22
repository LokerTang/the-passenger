/**
 * 桌面端首次启动快照准备：轮询后台下载/导入进度，失败后可手动重试。
 *
 * 快照不再随安装包分发：本地库里没有快照标记时，后端启动即后台按清单下载
 * （Gitee 主源 / GitHub 镜像），校验 sha256 后解压导入。下载期间照常可以查询。
 */
import { computed, onBeforeUnmount, ref } from 'vue'
import { fetchSnapshotStatus, retrySnapshot, type SnapshotStatus } from '../api'

export interface SnapshotOptions {
  /** 快照就绪后刷新一次数据统计（站点数/缓存条数可能变化） */
  onReady?: () => void
}

export function useSnapshot(opts: SnapshotOptions = {}) {
  const snapshotStatus = ref<SnapshotStatus | null>(null)
  const snapshotBusy = ref(false)
  let timer = 0
  let readyNotified = false

  const snapshotActive = computed(() => {
    const s = snapshotStatus.value?.state
    return s === 'checking' || s === 'downloading' || s === 'importing' || s === 'failed'
  })
  const snapshotFailed = computed(() => snapshotStatus.value?.state === 'failed')
  const snapshotProgressPct = computed(() =>
    Math.max(0, Math.min(100, Math.round((snapshotStatus.value?.progress || 0) * 100))),
  )
  const snapshotUpdating = computed(() => snapshotStatus.value?.mode === 'update')
  const snapshotTitle = computed(() => {
    const s = snapshotStatus.value?.state
    if (s === 'failed') return '离线数据下载失败'
    if (snapshotUpdating.value) {
      if (s === 'checking') return '正在检查离线数据更新…'
      if (s === 'importing') return '正在导入新版离线数据…'
      return '正在下载新版离线数据'
    }
    if (s === 'checking') return '首次启动 · 正在获取离线数据清单…'
    if (s === 'importing') return '首次启动 · 正在解压并导入离线数据…'
    return '首次启动 · 正在下载离线数据'
  })
  const snapshotDetail = computed(() => {
    const st = snapshotStatus.value
    if (!st) return ''
    if (st.state === 'failed') return st.error || '暂时无法获取离线数据'
    if (st.state === 'downloading') return `已下载 ${snapshotProgressPct.value}%（约 5 MB）`
    if (st.state === 'importing') return '最后一步：写入本地查询缓存…'
    return '正在连接 Gitee / GitHub 镜像'
  })

  async function loadStatus(): Promise<void> {
    try {
      snapshotStatus.value = await fetchSnapshotStatus()
    } catch {
      /* 后端还没就绪或接口失败：保持原状态，下次轮询再试 */
    }
  }

  function stopPoll(): void {
    if (timer) {
      window.clearInterval(timer)
      timer = 0
    }
  }

  function notifyReady(): void {
    if (readyNotified) return
    readyNotified = true
    opts.onReady?.()
  }

  function startPoll(): void {
    if (timer) return
    timer = window.setInterval(async () => {
      await loadStatus()
      const st = snapshotStatus.value?.state
      if (st === 'ready') {
        stopPoll()
        notifyReady()
      } else if (st === 'failed' || st === 'idle') {
        stopPoll()
      }
    }, 600)
  }

  async function refreshSnapshot(): Promise<void> {
    await loadStatus()
    const st = snapshotStatus.value?.state
    if (st === 'checking' || st === 'downloading' || st === 'importing') startPoll()
    else if (st === 'ready') notifyReady()
  }

  async function retrySnapshotDownload(): Promise<void> {
    if (snapshotBusy.value) return
    snapshotBusy.value = true
    try {
      await retrySnapshot()
      await loadStatus()
      startPoll()
    } catch {
      await loadStatus()
    } finally {
      snapshotBusy.value = false
    }
  }

  onBeforeUnmount(stopPoll)

  return {
    snapshotStatus,
    snapshotActive,
    snapshotFailed,
    snapshotProgressPct,
    snapshotTitle,
    snapshotDetail,
    snapshotUpdating,
    snapshotBusy,
    refreshSnapshot,
    retrySnapshotDownload,
    stopSnapshotPoll: stopPoll,
  }
}
