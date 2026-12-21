/**
 * 一次可达性查询的状态机：参数、进度、SSE、静态包直读、渐进结果。
 *
 * 从 App.vue 抽出来之前，它和抽屉、设置、更新、分享、天气全写在一个
 * 1500 行的组件里；现在只通过回调把「结果就绪」交给宿主（App）去联动
 * 天气预取、移动端转场、记忆查询等。
 */
import { computed, ref, type Ref } from 'vue'
import {
  createReach,
  searchCities,
  subscribeTask,
  type CityHit,
  type ProgressEvent,
  type ReachResult,
} from '../api'
import { loadStaticResult, type StaticIndex } from '../staticdata'
import { saveLastQuery } from '../storage'
import { trackCity, trackSearch } from '../analytics'
import { cardsFromLivePoints, type PlaceCard } from '../cards'
import { localDay } from '../queryParams'
import {
  DEFAULT_TRAIN_TYPES,
  TYPE_OPTIONS,
  isTypeActive,
  toggleTypeSelection,
} from '../trainTypes'

export { TYPE_OPTIONS }

export interface ReachQueryOptions {
  staticMode: boolean
  staticIndex: Ref<StaticIndex | null>
  ensureIndex: () => Promise<StaticIndex>
  /** 共享提示条（设置/分享也会写它） */
  notice: Ref<string>
  /** 结果就绪（含静态包直读）：宿主用来重置/预取天气、移动端转场等 */
  onResult: (result: ReachResult) => void
  /** 新查询开始：宿主作废旧请求（如天气）、清掉分享路径、收起侧栏等 */
  onSearchStart?: () => void
  /** 后端查询真正结束（用于刷新统计等） */
  onDone?: () => void
  /** 记住本次查询（最近查询入口） */
  onLastQuery?: (q: { origin: string; hours: number }) => void
}

export function useReachQuery(opts: ReachQueryOptions) {
  const origin = ref('深圳')
  const hours = ref(3)
  const dateStr = ref(localDay(1))
  const dateMin = localDay(0)
  const dateMax = localDay(14)
  const types = ref<string[]>([...DEFAULT_TRAIN_TYPES])

  const busy = ref(false)
  const progress = ref({ done: 0, total: 0, message: '' })
  const etaSeconds = ref(0)
  let startedAt = 0
  const result = ref<ReachResult | null>(null)
  const livePoints = ref<ReachResult['points']>([])
  const errorMsg = ref('')

  const suggestions = ref<CityHit[]>([])
  const showSuggest = ref(false)

  let suggestTimer: number | undefined
  let unsubscribe: (() => void) | null = null

  const maxMinutes = computed(() => Math.round(hours.value * 60))
  const progressPct = computed(() => {
    if (!progress.value.total) return busy.value ? 6 : 0
    return Math.min(100, Math.round((progress.value.done / progress.value.total) * 100))
  })
  /** 查询进行中拿到渐进点就先用同一套卡片口径渲染列表 */
  const liveCards = computed<PlaceCard[]>(() => cardsFromLivePoints(livePoints.value))

  /** 记住这次查询，下次打开直接恢复 */
  function rememberQuery(): void {
    const o = origin.value.trim()
    if (!o) return
    saveLastQuery({ origin: o, hours: hours.value, date: dateStr.value || '' })
    // 同步内存态：否则移动端回首页后「最近查询」还是上一次会话的旧值
    opts.onLastQuery?.({ origin: o, hours: hours.value })
  }

  function onOriginInput(): void {
    window.clearTimeout(suggestTimer)
    const q = origin.value.trim()
    if (!q) {
      suggestions.value = []
      return
    }
    suggestTimer = window.setTimeout(async () => {
      try {
        if (opts.staticMode) {
          // 静态模式：只从内置城市清单里匹配
          const all = opts.staticIndex.value?.cities || []
          const items = all
            .filter((c) => c.city.startsWith(q))
            .slice(0, 8)
            .map((c) => ({ name: c.city, city: c.city, province: '' }))
          suggestions.value = items as any
          showSuggest.value = items.length > 0
          return
        }
        const res = await searchCities(q)
        suggestions.value = res.items
        showSuggest.value = res.items.length > 0
      } catch {
        suggestions.value = []
      }
    }, 220)
  }

  function pickCity(name: string): void {
    origin.value = name
    showSuggest.value = false
  }

  function toggleType(key: string): void {
    const opt = TYPE_OPTIONS.find((o) => o.key === key)
    if (!opt) return
    types.value = toggleTypeSelection(types.value, opt)
  }

  function typeOn(key: string): boolean {
    return isTypeActive(types.value, key)
  }

  function handleEvent(evt: ProgressEvent): void {
    if (evt.message) progress.value.message = evt.message
    if (typeof evt.done === 'number') progress.value.done = evt.done
    if (typeof evt.total === 'number') progress.value.total = evt.total
    // 渐进结果：后端边抓边回传已发现的点（先近后远）
    if (Array.isArray((evt as any).points) && !result.value) {
      livePoints.value = (evt as any).points
    }

    // 用"已用时间 / 已完成数"推算剩余，比固定文案诚实得多
    const { done, total } = progress.value
    if (done >= 3 && total > done) {
      const perItem = (Date.now() - startedAt) / 1000 / done
      etaSeconds.value = Math.round(perItem * (total - done))
    } else {
      etaSeconds.value = 0
    }
    if (evt.phase === 'blocked') {
      opts.notice.value = '12306 暂时限制了本机访问，已展示已获取的部分结果。建议稍后再试。'
    }
    if (evt.phase === 'done' || evt.phase === 'failed') {
      // 服务内部先发一条不带 result 的 done（仅进度 100%），随后 TaskHub 才带结果发最终事件。
      // 不能在这里提前 busy=false，否则结果到达前会闪一下“首页引导/空状态”。
      if (evt.phase === 'done' && evt.result === undefined && evt.error === undefined) return
      busy.value = false
      if (evt.error) {
        errorMsg.value = evt.error.message
      }
      if (evt.result) {
        result.value = evt.result
        trackSearch()
        trackCity(evt.result?.query?.origin || origin.value.trim())
        rememberQuery()
        // 宿主：顺序与旧逻辑一致 —— 先天气预取，再按统计给提示
        const s = evt.result.stats
        if (s.blocked) opts.notice.value = '部分线路因访问限制未能查询，结果可能不完整。'
        else if (s.offline_miss && s.county_count === 0)
          opts.notice.value = '离线模式下没有这座城市的时刻表数据。请关闭离线模式联网查询，或换一座已缓存的城市。'
        else if (s.cached) opts.notice.value = '本次结果来自本地缓存，可点击「重新查询」获取最新数据。'
        else opts.notice.value = ''
        opts.onResult(evt.result)
      }
      opts.onDone?.()
    }
  }

  async function runSearch(force = false): Promise<void> {
    if (busy.value) return
    errorMsg.value = ''
    opts.notice.value = ''
    showSuggest.value = false
    busy.value = true
    startedAt = Date.now()
    etaSeconds.value = 0
    progress.value = { done: 0, total: 0, message: '正在建立会话…' }
    result.value = null
    livePoints.value = []
    opts.onSearchStart?.()

    unsubscribe?.()
    unsubscribe = null

    // 移动端静态模式：无后端，直接读打包进来的只读数据
    if (opts.staticMode) {
      try {
        if (!opts.staticIndex.value) await opts.ensureIndex()
        const idx = opts.staticIndex.value
        const hit = idx?.cities.find((c) => c.city.startsWith(origin.value.trim()))
        if (!idx || !hit) {
          throw new Error(
            `静态数据里没有「${origin.value.trim()}」，可试试：${(idx?.cities || [])
              .slice(0, 6)
              .map((c) => c.city)
              .join('、')}`,
          )
        }
        const r = await loadStaticResult(hit, hours.value)
        result.value = r
        trackSearch()
        trackCity(hit.city)
        busy.value = false
        rememberQuery()
        opts.onResult(r)
      } catch (e: any) {
        busy.value = false
        errorMsg.value = e?.message || '静态数据读取失败'
      }
      return
    }

    try {
      const { task_id } = await createReach({
        origin: origin.value.trim(),
        max_minutes: maxMinutes.value,
        date: dateStr.value || null,
        train_types: types.value,
        force_refresh: force,
      })
      unsubscribe = subscribeTask(task_id, handleEvent, (err) => {
        busy.value = false
        errorMsg.value = err.message
      })
    } catch (e: any) {
      busy.value = false
      errorMsg.value = e?.message || '查询失败'
    }
  }

  function dispose(): void {
    unsubscribe?.()
    unsubscribe = null
    window.clearTimeout(suggestTimer)
  }

  return {
    origin,
    hours,
    dateStr,
    dateMin,
    dateMax,
    types,
    busy,
    progress,
    progressPct,
    etaSeconds,
    result,
    livePoints,
    liveCards,
    errorMsg,
    suggestions,
    showSuggest,
    maxMinutes,
    onOriginInput,
    pickCity,
    toggleType,
    typeOn,
    runSearch,
    rememberQuery,
    dispose,
  }
}
