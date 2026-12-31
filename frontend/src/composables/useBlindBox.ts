/** 周末去哪儿（盲盒）状态：打开抽屉、抽签/换一个、日期、偏好、分享链接。 */
import { computed, ref, type Ref } from 'vue'
import {
  buildBlindLink,
  drawBlindBox,
  findSharedCandidate,
  loadBlindBoxPrefs,
  nextWeekendDate,
  saveBlindBoxPrefs,
  shiftDate,
  type BlindBoxPrefs,
  type BlindDraw,
} from '../blindBox'
import { validDate } from '../queryParams'
import { loadStaticCityRaw, loadStaticIndex } from '../staticdata'

function baseCity(name: string): string {
  return (name || '').trim().replace(/(特别行政区|自治州|地区|盟|市)$/u, '')
}

export function useBlindBox(opts: { visited: Ref<string[]> }) {
  const prefs = ref<BlindBoxPrefs>(loadBlindBoxPrefs())
  const open = ref(false)
  const loading = ref(false)
  const error = ref('')
  const notice = ref('')
  const origin = ref('')
  const hours = ref(3)
  const date = ref(nextWeekendDate())
  const round = ref(0)
  const draw = ref<BlindDraw | null>(null)
  const shownKeys = ref<string[]>([])
  const blocks = ref<Record<string, any> | null>(null)

  const shareLink = computed(() => {
    const d = draw.value
    if (!d || typeof location === 'undefined') return ''
    return buildBlindLink(`${location.origin}${location.pathname}`, {
      origin: origin.value,
      hours: hours.value,
      date: date.value,
      key: d.candidate.key,
    })
  })

  async function loadBlocks(): Promise<Record<string, any> | null> {
    if (blocks.value) return blocks.value
    const idx = await loadStaticIndex()
    const want = baseCity(origin.value)
    const entry =
      idx.cities.find((c) => c.city === origin.value.trim()) ||
      idx.cities.find((c) => baseCity(c.city) === want)
    if (!entry) {
      error.value = `「${origin.value.trim() || '该城市'}」暂未收录离线数据，换个出发城市或先用普通查询`
      return null
    }
    blocks.value = await loadStaticCityRaw(entry)
    return blocks.value
  }

  async function run(forceKey?: string): Promise<void> {
    loading.value = true
    error.value = ''
    if (!forceKey) draw.value = null
    try {
      const data = await loadBlocks()
      if (!data) return
      if (forceKey) {
        const hit = findSharedCandidate(data, hours.value, origin.value, forceKey)
        if (hit) {
          draw.value = {
            candidate: hit.candidate,
            referenceDate: hit.referenceDate,
            widenedFrom: hours.value,
            widenedTo: hit.hours,
            relaxedVisited: false,
            poolSize: 1,
          }
          return
        }
        notice.value = '分享的目的地已不在当前数据中，已重新为你抽取'
      }
      const got = drawBlindBox({
        blocks: data,
        hours: hours.value,
        origin: origin.value,
        date: date.value,
        round: round.value,
        visited: opts.visited.value,
        avoidVisited: prefs.value.avoidVisited,
        shownKeys: shownKeys.value,
      })
      if (!got) {
        draw.value = null
        error.value = `当前 ${hours.value} 小时档位没有可去的地方，换长一点时长或换个出发地试试`
        return
      }
      draw.value = got
    } catch (e: any) {
      error.value = e?.message || '读取离线数据失败'
      draw.value = null
    } finally {
      loading.value = false
    }
  }

  async function openBlindBox(input: {
    origin: string
    hours: number
    date?: string
    to?: string
  }): Promise<void> {
    origin.value = input.origin || '深圳'
    hours.value = Math.max(1, Math.min(5, Math.round(Number(input.hours) || 3)))
    const today = new Date()
    date.value =
      input.date && validDate(input.date, today) ? input.date : nextWeekendDate(today)
    blocks.value = null
    shownKeys.value = []
    notice.value = ''
    error.value = ''
    round.value = 0
    draw.value = null
    open.value = true
    await run(input.to)
  }

  function closeBlindBox(): void {
    open.value = false
  }

  async function nextBlindBox(): Promise<void> {
    if (loading.value) return
    if (draw.value) {
      shownKeys.value = [...shownKeys.value, draw.value.candidate.key].slice(-80)
    }
    round.value += 1
    notice.value = ''
    await run()
  }

  async function setBlindDate(next: string): Promise<void> {
    if (!validDate(next)) return
    date.value = next
    round.value += 1
    shownKeys.value = []
    notice.value = ''
    await run()
  }

  async function stepBlindDate(delta: number): Promise<void> {
    await setBlindDate(shiftDate(date.value, delta))
  }

  async function setAvoidVisited(value: boolean): Promise<void> {
    prefs.value = { ...prefs.value, avoidVisited: !!value }
    saveBlindBoxPrefs(prefs.value)
    if (open.value) {
      round.value += 1
      shownKeys.value = []
      notice.value = ''
      await run()
    }
  }

  return {
    open,
    loading,
    error,
    notice,
    origin,
    hours,
    date,
    draw,
    shareLink,
    avoidVisited: computed(() => prefs.value.avoidVisited),
    openBlindBox,
    closeBlindBox,
    nextBlindBox,
    stepBlindDate,
    setAvoidVisited,
  }
}
