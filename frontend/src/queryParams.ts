/** 日期与深链参数：全部按本地日历算（不能用 toISOString：东八区 00:00–08:00 会退成昨天）。 */

export function localDay(offset = 0, now: Date = new Date()): string {
  const d = new Date(now.getTime())
  d.setDate(d.getDate() + offset)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** 12306 只预售 15 天内车票：只接受今天到 +14 天的 YYYY-MM-DD */
export function validDate(v: string | null | undefined, now: Date = new Date()): v is string {
  return (
    !!v &&
    /^\d{4}-\d{2}-\d{2}$/.test(v) &&
    v >= localDay(0, now) &&
    v <= localDay(14, now)
  )
}

export interface DeepLink {
  origin?: string
  hours?: number
  date?: string
  /** 盲盒分享：box=1 打开「周末去哪儿」 */
  box?: boolean
  /** 盲盒分享：主选目的地 `省|市|区县`（只带主选） */
  to?: string
  auto: boolean
  /** 是否带任何查询参数（有就不恢复上次查询） */
  hasQuery: boolean
}

/** 解析 `?q=深圳&h=3&d=2026-12-22&auto=1` 这类深链，方便分享同一次查询 */
export function parseDeepLink(search: string, now: Date = new Date()): DeepLink {
  const params = new URLSearchParams(search || '')
  const out: DeepLink = { auto: params.get('auto') === '1', hasQuery: false }
  const q = (params.get('q') || '').trim()
  if (q) {
    out.origin = q.slice(0, 20)
    out.hasQuery = true
  }
  const hRaw = params.get('h')
  if (hRaw !== null && hRaw !== '') {
    const h = Math.round(Number(hRaw))
    // 旧分享链接可能带 2.5/6；非法值兜底 3，但只要有 h 仍算深链
    out.hours = h >= 1 && h <= 5 ? h : 3
    out.hasQuery = true
  }
  const d = params.get('d')
  if (d) {
    if (validDate(d, now)) out.date = d
    out.hasQuery = true
  }
  if (params.get('box') === '1') {
    out.box = true
    out.hasQuery = true
  }
  const to = (params.get('to') || '').trim()
  if (/^[^|]{1,20}\|[^|]{1,20}\|[^|]{1,20}$/.test(to)) {
    out.to = to
    out.hasQuery = true
  }
  return out
}
