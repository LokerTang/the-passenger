/**
 * 离线数据（数据包）更新：原生 APK 与网页 PWA 共用。
 *
 * 只换「内置的只读静态数据」，不联网查询车次。数据发布与发版因此解耦：
 * 桌面端攒好数据包上传后，客户端点一下检查/更新就能拿到新数据。
 */
import { computed, ref } from 'vue'
import {
  applyUpdate as applyDataUpdate,
  checkForUpdate,
  currentDataInfo,
  resetToBuiltin,
  type DataManifest,
  type LocalDataInfo,
} from '../dataUpdate'

export interface OfflineDataOptions {
  /** 每次数据换层后重新读一次静态索引（否则界面还读旧层） */
  reloadIndex: () => Promise<void>
}

export function useOfflineData(opts: OfflineDataOptions) {
  const dataSheetOpen = ref(false)
  const dataCurrent = ref<LocalDataInfo | null>(null)
  const dataRemote = ref<DataManifest | null>(null)
  const dataHasUpdate = ref(false)
  const dataChecking = ref(false)
  const dataApplying = ref(false)
  const dataProgress = ref('')
  const dataError = ref('')
  const dataNotice = ref('')

  const dataSummary = computed(() => {
    const c = dataCurrent.value
    // 没读到之前返回空串：查询页会退化成「已覆盖 N 城」，
    // 而不是把「离线数据」当成版本摘要又显示一遍（重复两次）
    if (!c) return ''
    const when = (c.generated_at || '').slice(0, 10)
    // 覆盖了多少城市是用户关心的；总点数是内部数据量，摆出来只会让人困惑
    return `${when} · ${c.city_count} 城`
  })

  async function refreshDataInfo(): Promise<void> {
    try {
      dataCurrent.value = await currentDataInfo()
    } catch {
      /* 读不到就保持原样，不影响查询 */
    }
  }

  async function checkData(force: boolean, silent = false): Promise<void> {
    if (dataChecking.value || dataApplying.value) return
    dataChecking.value = true
    if (!silent) {
      dataError.value = ''
      dataNotice.value = ''
    }
    try {
      const r = await checkForUpdate(force)
      if (r.current) dataCurrent.value = r.current
      dataRemote.value = r.remote
      dataHasUpdate.value = r.hasUpdate
      // 静默检查只负责点亮红点，任何提示都不弹
      if (silent) return
      if (r.error) dataError.value = r.error
      else if (!r.hasUpdate) dataNotice.value = r.skipped ? '刚刚已经检查过了。' : '已是最新的离线数据。'
    } catch (e: any) {
      if (!silent) dataError.value = e?.message || '检查更新失败'
    } finally {
      dataChecking.value = false
    }
  }

  function closeDataSheet(): void {
    dataSheetOpen.value = false
  }

  function openDataSheet(): void {
    dataSheetOpen.value = true
    dataError.value = ''
    dataNotice.value = ''
    refreshDataInfo()
    // 用户主动打开就算一次显式检查，不受每日节流限制
    checkData(true)
  }

  async function doDataUpdate(): Promise<void> {
    const m = dataRemote.value
    if (!m || dataApplying.value) return
    dataApplying.value = true
    dataError.value = ''
    dataNotice.value = ''
    dataProgress.value = '正在下载…'
    try {
      await applyDataUpdate(m, (p) => {
        if (p.phase === 'download') {
          dataProgress.value = p.total ? `正在下载 ${Math.round((p.done / p.total) * 100)}%` : '正在下载…'
        } else if (p.phase === 'verify') {
          dataProgress.value = '正在校验完整性…'
        } else {
          dataProgress.value = '正在写入本地…'
        }
      })
      dataHasUpdate.value = false
      dataNotice.value = '数据已更新，立即生效。'
      // applyUpdate 会把层重置回 builtin，必须立刻重读索引才会重新识别 remote 层；
      // 否则界面已显示“已更新”，查询仍读内置旧数据直到重启
      try {
        await opts.reloadIndex()
      } catch {
        /* 索引读取失败时保留旧缓存，用户重开应用仍可恢复 */
      }
      await refreshDataInfo()
    } catch (e: any) {
      dataError.value = e?.message || '更新失败'
    } finally {
      dataApplying.value = false
      dataProgress.value = ''
    }
  }

  async function doDataReset(): Promise<void> {
    if (dataApplying.value) return
    dataApplying.value = true
    dataError.value = ''
    dataNotice.value = ''
    try {
      await resetToBuiltin()
      dataHasUpdate.value = false
      dataRemote.value = null
      dataNotice.value = '已恢复应用内置数据。'
      await opts.reloadIndex().catch(() => {})
      await refreshDataInfo()
    } catch (e: any) {
      dataError.value = e?.message || '恢复失败'
    } finally {
      dataApplying.value = false
    }
  }

  return {
    dataSheetOpen,
    dataCurrent,
    dataRemote,
    dataHasUpdate,
    dataChecking,
    dataApplying,
    dataProgress,
    dataError,
    dataNotice,
    dataSummary,
    refreshDataInfo,
    checkData,
    openDataSheet,
    closeDataSheet,
    doDataUpdate,
    doDataReset,
  }
}
