/** 与本地后端通信的极薄封装：同源部署，无 CORS、无硬编码域名。 */

export interface CityHit {
  name: string
  province: string
  lng: number
  lat: number
  station_count: number
  stations: { name: string; code: string; county: string }[]
}

export interface TrainItem {
  code: string
  from?: string
  dep: string
  arr: string
  minutes: number
  price: number | null
  seats: Record<string, { price: number | null; discount: number | null; left?: string }>
}

export interface StationItem {
  station: string
  code: string
  city: string
  county: string
  province: string
  lng: number
  lat: number
  minutes: number
  distance: number
  price: number | null
  discount: number | null
  train_count: number
  /** 坐标精度：station=真实站址，county=区县中心近似，city=城市中心近似（缺省按旧包处理） */
  precision?: string
  trains: TrainItem[]
}

export interface CountyNode {
  county: string
  minutes: number
  price: number | null
  stations: StationItem[]
}

export interface CityNode {
  city: string
  minutes: number
  station_count: number
  counties: CountyNode[]
}

export interface ProvinceNode {
  province: string
  cities: CityNode[]
}

export interface ReachResult {
  query: {
    origin: string
    origin_center?: [number, number]
    origin_stations: string[]
    max_minutes: number
    date: string
    train_types: string[]
    fetched_at: string
    reference_date?: string | null
  }
  stats: Record<string, number | boolean>
  groups: ProvinceNode[]
  points: {
    name: string
    place: string
    city: string
    province: string
    lng: number
    lat: number
    minutes: number
    price: number | null
    trains: number
  }[]
  isochrones?: { minutes: number; rings: [number, number][][] }[]
  /** 一次中转候选（估算，基于已缓存线路；仅替代该档直达缺失的城市） */
  transfers?: any[]
}

export interface ProgressEvent {
  phase: string
  done?: number
  total?: number
  found?: number
  message?: string
  result?: ReachResult | null
  error?: { code: string; message: string } | null
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  })
  const text = await resp.text()
  let body: any = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    throw new Error('服务返回了非 JSON 内容')
  }
  if (!resp.ok) {
    const msg = body?.error?.message || `请求失败（${resp.status}）`
    throw new Error(msg)
  }
  return body as T
}

export function searchCities(q: string) {
  return request<{ items: CityHit[] }>(`/api/cities/search?q=${encodeURIComponent(q)}&limit=8`)
}

export function createReach(payload: {
  origin: string
  max_minutes: number
  date: string | null
  train_types: string[]
  force_refresh?: boolean
}) {
  return request<{ task_id: string; status: string }>('/api/reach', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function subscribeTask(
  taskId: string,
  onEvent: (evt: ProgressEvent) => void,
  onError: (err: Error) => void,
): () => void {
  const es = new EventSource(`/api/reach/${taskId}/stream`)
  let closed = false

  es.onmessage = (e) => {
    let evt: ProgressEvent
    try {
      evt = JSON.parse(e.data)
    } catch {
      return
    }
    onEvent(evt)
    // 只有拿到结果或错误才算真正结束；单纯收到 done 相位时服务端可能还会补发结果
    const terminal =
      evt.phase === 'failed' || (evt.phase === 'done' && (evt.result !== undefined || evt.error !== undefined))
    if (terminal) {
      closed = true
      es.close()
    }
  }
  es.onerror = () => {
    if (closed) return
    es.close()
    onError(new Error('与本地服务的连接中断'))
  }
  return () => es.close()
}

export function fetchStats() {
  return request<{ stations: number; cities: number; od_cache_entries: number }>('/api/stats')
}

// ---------------------------------------------------------------- 首次运行快照

export interface SnapshotStatus {
  state: 'idle' | 'checking' | 'downloading' | 'importing' | 'ready' | 'failed'
  /** first_run = 首次准备；update = 已有快照时后台检查/更新 */
  mode?: 'first_run' | 'update'
  progress: number
  error: string
  data_version?: string
  source?: string
  imported?: number
  has_snapshot?: boolean
  needed?: boolean
}

export function fetchSnapshotStatus() {
  return request<SnapshotStatus>('/api/snapshot/status')
}

export function retrySnapshot() {
  return request<{ ok: boolean; started?: boolean; error?: string }>('/api/snapshot/retry', {
    method: 'POST',
  })
}

// ---------------------------------------------------------------- 在线更新

export interface UpdatePackage {
  name?: string
  url?: string
  /** 备用下载地址（如 GitHub 镜像）；主源失败/校验不过时由后端依次回退 */
  mirrors?: string[]
  size?: number
  sha256?: string
}

export interface UpdateInfo {
  ok: boolean
  current: string
  latest?: string
  has_update?: boolean
  released_at?: string
  notes?: string[]
  package?: UpdatePackage
  page?: string
  message?: string
}

export interface UpdateState {
  status: 'idle' | 'downloading' | 'ready' | 'failed'
  progress: number
  error: string
  path: string
}

export async function checkUpdate(): Promise<UpdateInfo> {
  const res = await fetch('/api/update/check')
  if (!res.ok) throw new Error('检查更新失败')
  return res.json()
}

export async function downloadUpdate(pkg: UpdatePackage): Promise<void> {
  const res = await fetch('/api/update/download', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ package: pkg }),
  })
  if (!res.ok) throw new Error('下载更新失败')
}

export async function getUpdateState(): Promise<UpdateState> {
  const res = await fetch('/api/update/state')
  return res.json()
}

export async function applyUpdate(): Promise<{ ok: boolean; restarting?: boolean }> {
  const res = await fetch('/api/update/apply', { method: 'POST' })
  if (!res.ok) throw new Error('应用更新失败')
  return res.json()
}

// ---------------------------------------------------------------- 设置

export interface AppSettings {
  data_dir: string
  default_data_dir: string
  auto_update: boolean
  offline: boolean
  db_size_mb: number
  cache?: { od_cache: number; reach_cache: number; station_hsr: number }
}

export async function getSettings(): Promise<AppSettings> {
  const res = await fetch('/api/settings')
  if (!res.ok) throw new Error('读取设置失败')
  return res.json()
}

export async function saveSettings(p: Partial<AppSettings>): Promise<{ ok: boolean; restart_required?: boolean; data_dir?: string }> {
  const res = await fetch('/api/settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(p),
  })
  if (!res.ok) throw new Error(await _err(res))
  return res.json()
}

export async function clearCache(scope: 'results' | 'all'): Promise<{ ok: boolean; deleted: number; db_size_mb: number }> {
  const res = await fetch('/api/settings/clear-cache', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope }),
  })
  if (!res.ok) throw new Error(await _err(res))
  return res.json()
}

export async function exportDiagnostics(): Promise<{ ok: boolean; path: string }> {
  const res = await fetch('/api/settings/diagnostics', { method: 'POST' })
  if (!res.ok) throw new Error(await _err(res))
  return res.json()
}

export async function restartApp(): Promise<{ ok: boolean }> {
  const res = await fetch('/api/settings/restart', { method: 'POST' })
  if (!res.ok) throw new Error('重启失败')
  return res.json()
}

async function _err(res: Response): Promise<string> {
  try {
    const j = await res.json()
    return j?.error?.message || res.statusText
  } catch {
    return res.statusText
  }
}

// ---------------------------------------------------------------- 分享图

export async function saveShareImage(image: string, filename: string): Promise<{ ok: boolean; path: string; dir: string }> {
  const res = await fetch('/api/share/image', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ image, filename }),
  })
  if (!res.ok) throw new Error(await _err(res))
  return res.json()
}

export async function openShareFolder(): Promise<{ ok: boolean }> {
  const res = await fetch('/api/share/open-folder', { method: 'POST' })
  if (!res.ok) throw new Error('打开文件夹失败')
  return res.json()
}


// ---------------------------------------------------------------- 天气

export interface WeatherPoint {
  lng: number
  lat: number
  temp: number | null
  code: number | null
  text: string
  icon: string
  kind: 'sun' | 'cloud' | 'rain' | 'snow' | 'fog' | 'thunder'
  is_day: boolean
  /** 体感温度（摄氏度） */
  feels?: number | null
  /** 相对湿度 % */
  humidity?: number | null
  /** 风速 km/h */
  wind?: number | null
  /** 查询日期当天的预报（Open-Meteo daily）：date -> 简要天气 */
  days?: Record<string, WeatherDay>
  /** 上游失败时回落到的旧缓存（超过 30 分钟 TTL） */
  stale?: boolean
}

export interface WeatherDay {
  code: number | null
  text: string
  icon: string
  kind: WeatherPoint['kind']
  tmax?: number | null
  tmin?: number | null
  /** 降水概率 % */
  rain?: number | null
}

export interface RuntimeInfo {
  offline: boolean
  weather_available: boolean
  version: string
}

export async function fetchRuntime(): Promise<RuntimeInfo> {
  return request<RuntimeInfo>('/api/runtime')
}

export async function fetchWeather(points: Array<[number, number]>): Promise<{ points: WeatherPoint[]; source: string }> {
  const q = points.map(([lng, lat]) => `${lng},${lat}`).join(';')
  return request(`/api/weather?points=${encodeURIComponent(q)}`)
}
