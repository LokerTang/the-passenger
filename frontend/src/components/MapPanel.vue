<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
// echarts 体积大且只在挂载后才需要，改成动态 import 拆成独立 chunk，
// 首屏不必等它下载/解析（type-only 导入不参与打包）。
import type { ECharts } from 'echarts'
import type { ReachResult } from '../api'
import { resolvedTheme } from '../theme'

const props = defineProps<{
  points: ReachResult['points']
  origin: { name: string; lng: number; lat: number } | null
  maxMinutes: number
  activePlace: string | null
  isochrones?: ReachResult['isochrones']
  /** 查询进行中：用渐进点先画出来，视野自动跟随但保持锁定 */
  live?: boolean
  /**
   * 只读示意（移动端）：不可拖动/缩放、无涟漪、无阴影、无 tooltip。
   * 唯一交互是「点省份」，只 emit 事件，不切换视图状态。
   */
  readonly?: boolean
  /** 只读模式下当前聚焦的省：只有它画站点，其余只画省界，避免一次画几百个点 */
  focusProvince?: string | null
}>()

const emit = defineEmits<{
  (e: 'select', place: string): void
  (e: 'selectProvince', province: string): void
}>()

const el = ref<HTMLDivElement | null>(null)
const chart = shallowRef<ECharts | null>(null)
// 每个实例各自一份（曾在模块顶层声明，重复挂载会不断累积重名省）
const allProv: string[] = []
let ro: ResizeObserver | null = null
let disposed = false

const ready = ref(false)
const hasData = ref(false)

// 两种状态：概览（锁定视野，只看可达省份的淡色轮廓） / 明细（可漫游，只看菱形站点）
const detailMode = ref(false)

// 车程分档只用同一个色相（青灰绿）的深浅，不用"绿-黄-橙-红"彩虹渐变：
// 彩虹式分档看起来像默认的仪表盘配色，而且会让"深色=慢"和"站点色"两个语义打架。
// 近的浅、远的深，唯一的高饱和色留给车站圆点。
//
// 颜色本身写在 styles.css 的令牌里（深色主题另有一套）：canvas 读不到 CSS 变量，
// 只能在这里取一次计算值。所以主题一变必须重画，否则地图会停在旧配色上。
function cssVar(name: string): string {
  if (typeof window === 'undefined') return ''
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

interface Palette {
  ramp: string[]
  edge: string
  label: string
  land: string
  landHi: string
  line: string
  origin: string
  originRing: string
  dotRing: string
  dotHi: string
  accent: string
  station: string
  tipBg: string
  tipLine: string
  tipInk: string
  paper: string
}

function palette(): Palette {
  return {
    ramp: [1, 2, 3, 4, 5].map((i) => cssVar(`--map-${i}`)),
    edge: cssVar('--map-edge'),
    label: cssVar('--map-label'),
    land: cssVar('--map-land'),
    landHi: cssVar('--map-land-hi'),
    line: cssVar('--map-line'),
    origin: cssVar('--map-origin'),
    originRing: cssVar('--map-origin-ring'),
    dotRing: cssVar('--map-dot-ring'),
    dotHi: cssVar('--accent'),
    accent: cssVar('--accent'),
    station: cssVar('--map-station'),
    tipBg: cssVar('--map-tip-bg'),
    tipLine: cssVar('--map-tip-line'),
    tipInk: cssVar('--map-tip-ink'),
    paper: cssVar('--paper'),
  }
}

// 图例小色块的底色（模板里要用，跟着主题走）
const swatchColor = computed(() => {
  resolvedTheme.value
  return detailMode.value ? cssVar('--map-station') : cssVar('--map-2')
})

// 省份名归一化：数据里是「河北省/内蒙古自治区」全称，china.json 里是「河北/内蒙古」简称
const SPECIAL_PROV: Record<string, string> = {
  内蒙古自治区: '内蒙古',
  广西壮族自治区: '广西',
  宁夏回族自治区: '宁夏',
  新疆维吾尔自治区: '新疆',
  西藏自治区: '西藏',
  香港特别行政区: '香港',
  澳门特别行政区: '澳门',
}
function normProv(name: string | undefined | null): string {
  if (!name) return ''
  if (SPECIAL_PROV[name]) return SPECIAL_PROV[name]
  return name.replace(/(省|市|特别行政区|自治区)$/, '')
}



interface ProvAgg {
  prov: string
  count: number
  minMinutes: number
  cities: number
}
const provAgg = computed<ProvAgg[]>(() => {
  const map = new Map<string, { count: number; minMinutes: number; cities: Set<string> }>()
  for (const p of props.points) {
    const key = normProv(p.province)
    if (!key) continue
    let a = map.get(key)
    if (!a) {
      a = { count: 0, minMinutes: Infinity, cities: new Set() }
      map.set(key, a)
    }
    a.count += 1
    a.minMinutes = Math.min(a.minMinutes, p.minutes)
    a.cities.add(p.city)
  }
  return [...map.entries()].map(([prov, a]) => ({
    prov,
    count: a.count,
    minMinutes: a.minMinutes,
    cities: a.cities.size,
  }))
})

// 可抵达省份的集合（归一化名）
const reachProvSet = computed(() => new Set(provAgg.value.map((a) => a.prov)))

// 所有省份全量名（用于把不可达省份藏掉时逐一覆盖）：见上方实例内声明

// 概览/明细共用的目标视野：可达点的包围盒（带留白）
const reachBBox = computed<number[][]>(() => {
  const ps = props.points
  if (!ps.length) return [[73, 16], [136, 54]]
  const lngs = ps.map((p) => p.lng)
  const lats = ps.map((p) => p.lat)
  const padX = Math.max((Math.max(...lngs) - Math.min(...lngs)) * 0.22, 1.6)
  const padY = Math.max((Math.max(...lats) - Math.min(...lats)) * 0.22, 1.4)
  return [
    [Math.min(...lngs) - padX, Math.min(...lats) - padY],
    [Math.max(...lngs) + padX, Math.max(...lats) + padY],
  ]
})

const NATION_BBOX: number[][] = [
  [73, 16],
  [136, 54],
]

function lightFor(minutes: number, ramp: string[]): string {
  const max = Math.max(props.maxMinutes, 60)
  const t = Math.min(1, Math.max(0, minutes / max))
  return ramp[Math.min(ramp.length - 1, Math.floor(t * ramp.length))]
}

function fmtMinutes(m: number): string {
  if (!isFinite(m)) return '—'
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}

// ── 视野缓动：boundingCoords 没有原生过渡动画，手动按帧插值实现"自动放大"观感
const currentBBox = ref<number[][]>(NATION_BBOX)
let rafId = 0
function animateBBox(target: number[][], duration = 520) {
  const c = chart.value
  if (!c) return
  cancelAnimationFrame(rafId)
  const from = currentBBox.value
  const t0 = performance.now()
  const step = (now: number) => {
    const k = Math.min(1, (now - t0) / duration)
    const e = 1 - Math.pow(1 - k, 3) // easeOutCubic
    const cur = [
      [from[0][0] + (target[0][0] - from[0][0]) * e, from[0][1] + (target[0][1] - from[0][1]) * e],
      [from[1][0] + (target[1][0] - from[1][0]) * e, from[1][1] + (target[1][1] - from[1][1]) * e],
    ]
    c.setOption({ geo: { boundingCoords: cur } } as any, { lazyUpdate: false })
    if (k < 1) rafId = requestAnimationFrame(step)
    else currentBBox.value = target
  }
  rafId = requestAnimationFrame(step)
}

function render(animate = false) {
  const c = chart.value
  if (!c) return
  const p = palette()
  hasData.value = props.points.length > 0

  const aggMap = new Map(provAgg.value.map((a) => [a.prov, a]))
  // 只读模式永远停在概览态：即使有人调了 toggleDetail 也不进明细
  const detail = !props.readonly && detailMode.value && hasData.value
  // 查询进行中也先画站点（渐进），让用户看到结果一点点冒出来；此态仍锁定视野
  // 只读模式：只有当前聚焦的省画站点，其余省份只保留省界，避免一次画几百个点
  const focus = props.readonly ? (props.focusProvince || null) : null
  const showDots = props.readonly
    ? !!focus && hasData.value
    : detail || (!!props.live && hasData.value)

  // 省份着色
  // 概览：可达省淡色填充 + 省名；不可达省保持浅米色底（有地理参照，不喧宾夺主）
  // 明细：可达省淡色 + 省界；不可达省完全隐藏（透明），做到"停止渲染不可达省份"
  const regions = detail
    ? allProv.map((name) => {
        const a = aggMap.get(name)
        return a
          ? {
              name,
              itemStyle: { areaColor: lightFor(a.minMinutes, p.ramp), borderColor: p.edge, borderWidth: 0.8 },
              label: { show: true, formatter: name, color: p.label, fontSize: 10 },
            }
          : {
              name,
              itemStyle: { areaColor: 'transparent', borderColor: 'transparent', borderWidth: 0 },
              label: { show: false },
            }
      })
    : provAgg.value.map((a) => ({
        name: a.prov,
        itemStyle: { areaColor: lightFor(a.minMinutes, p.ramp), borderColor: p.edge, borderWidth: 0.9 },
        label: {
          show: true,
          formatter: a.prov,
          color: p.label,
          fontSize: 11,
          fontWeight: 'normal',
        },
      }))

  // 明细或查询中才画车站（黛蓝菱形，不再有等时圈彩圈）
  const dotPoints = focus
    ? props.points.filter((pt) => normProv(pt.province) === focus || pt.province === focus)
    : props.points
  // 注意别用 p 当回调参数：外层 p 是调色板，重名后颜色会跟着变成站点对象
  const scatter = showDots
    ? dotPoints.map((pt) => ({
        name: pt.name,
        value: [pt.lng, pt.lat, pt.minutes],
        place: pt.place,
        city: pt.city,
        province: pt.province,
        price: pt.price,
        trains: pt.trains,
        symbol: 'diamond',
        // 菱形面积约为同尺寸圆的一半，微调大一点保持视觉重量
        symbolSize: Math.min(14, 5 + Math.log2(pt.trains + 1) * 2),
      }))
    : []

  const originSeries = props.origin
    ? [
        {
          // 只读模式用静态圆点：effectScatter 的 period 循环会让整张图每帧重绘，
          // 移动端这是拖动卡顿的主要来源之一
          type: props.readonly ? 'scatter' : 'effectScatter',
          coordinateSystem: 'geo',
          data: [[props.origin.lng, props.origin.lat]],
          ...(props.readonly ? {} : { rippleEffect: { scale: 2, brushType: 'stroke', period: 5 } }),
          symbolSize: props.readonly ? 8 : 7,
          itemStyle: {
            color: p.origin,
            borderColor: p.originRing,
            borderWidth: 2,
          },
          zlevel: 3,
          tooltip: { show: false },
        },
      ]
    : []

  c.setOption(
    {
      backgroundColor: 'transparent',
      // 只读模式关掉全部动画：入场过渡、渐进渲染在低端机上都会掉帧
      animation: !props.readonly,
      geo: {
        map: 'china',
        roam: props.readonly ? false : detail, // 概览锁定，禁止缩放拖动；明细允许自由漫游
        silent: false,
        aspectScale: 0.9,
        boundingCoords: detail ? reachBBox.value : currentBBox.value,
        regions,
        // 陆地比图版底色亮一档，省界用比陆地深一档的细线：地图靠这两级色差立住，
        // 不再用阴影或渐变
        itemStyle: { areaColor: p.land, borderColor: p.line, borderWidth: 0.8 },
        emphasis: {
          itemStyle: { areaColor: p.landHi },
          label: { show: false },
        },
        select: { disabled: true },
      },
      tooltip: {
        show: !props.readonly,
        trigger: 'item',
        backgroundColor: p.tipBg,
        borderColor: p.tipLine,
        borderWidth: 1,
        padding: [9, 12],
        textStyle: { color: p.tipInk, fontSize: 12 },
        formatter: (p: any) => {
          if (p.seriesType === 'scatter') {
            const d = p.data || {}
            // 渐进点/异常数据可能缺字段：一律兜底，绝不把 undefined / NaN 甩给用户
            const mins = Number(d.value?.[2] ?? d.minutes)
            const hasMin = Number.isFinite(mins) && mins > 0
            const h = hasMin ? Math.floor(mins / 60) : 0
            const m = hasMin ? mins % 60 : 0
            const place = d.place || d.name || '未知地点'
            const where = [d.province, d.city].filter(Boolean).join(' ') || '—'
            const price = typeof d.price === 'number' ? `¥${d.price} 起` : '暂无票价'
            const trains = Number.isFinite(d.trains) ? `${d.trains} 趟` : '—'
            const dur = hasMin ? `${h ? h + ' 小时 ' : ''}${m} 分` : '—'
            return `<b style="font-family:serif;font-size:14px">${place}</b>
              <div style="color:var(--muted);font-size:11px;margin-top:2px">${where} · ${d.name || ''}</div>
              <div style="margin-top:6px">最快 <b>${dur}</b> · ${price} · ${trains}</div>`
          }
          if (!detail && p.componentType === 'geo') {
            const a = aggMap.get(p.name)
            if (!a) return ''
            return `<b style="font-family:serif;font-size:14px">${a.prov}</b>
              <div style="margin-top:4px;color:var(--muted);font-size:11px">可直达 ${a.count} 站 · ${a.cities} 个市</div>
              <div style="margin-top:2px">最快 <b>${fmtMinutes(a.minMinutes)}</b></div>`
          }
          return ''
        },
      },
      series: [
        ...originSeries,
        ...(showDots
          ? [
              {
                name: '可达车站',
                type: 'scatter',
                coordinateSystem: 'geo',
                data: scatter,
                itemStyle: {
                  color: p.station,
                  borderColor: p.dotRing,
                  borderWidth: 0.7,
                  // 阴影在几百个点上逐个合成非常慢，只读模式直接去掉
                  ...(props.readonly
                    ? {}
                    : { shadowBlur: 3, shadowColor: 'rgba(30,50,70,0.22)' }),
                },
                emphasis: {
                  scale: props.readonly ? 1 : 1.7,
                  itemStyle: { color: p.station, borderColor: p.origin, borderWidth: 1.2 },
                },
                zlevel: 2,
              },
            ]
          : []),
      ],
    },
    { notMerge: true },
  )

  // 概览态：数据就绪后自动缓动放大到可达省包围盒
  if (!detail && hasData.value) {
    if (props.live) {
      // 查询中：视野跟着已有结果走，但每次都直接设（不缓动），避免逐批抖动
      currentBBox.value = reachBBox.value
      c.setOption({ geo: { boundingCoords: reachBBox.value } } as any)
    } else if (animate) {
      animateBBox(reachBBox.value)
    } else {
      currentBBox.value = reachBBox.value
      c.setOption({ geo: { boundingCoords: reachBBox.value } } as any)
    }
  }
  if (!hasData.value) {
    currentBBox.value = NATION_BBOX
  }
}

function toggleDetail() {
  if (!hasData.value) return
  detailMode.value = !detailMode.value
  if (detailMode.value) {
    render(false) // 进入明细：直接用可达包围盒视野，允许漫游
  } else {
    render(true) // 回到概览：缓动回可达省范围
  }
}

function onSpace(e: KeyboardEvent) {
  if (props.readonly) return
  if (e.code !== 'Space' && e.key !== ' ') return
  if (e.defaultPrevented) return
  // 焦点在可交互控件上时，空格是控件的激活键：绝不能被地图抢走
  const ae = document.activeElement as HTMLElement | null
  const tag = ae?.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'BUTTON' || tag === 'A') return
  if (ae?.isContentEditable) return
  // 设置面板/抽屉/其他弹层打开时，空格也不属于地图
  if (document.querySelector('.overlay, .mask')) return
  e.preventDefault()
  toggleDetail()
}

function resetView() {
  if (detailMode.value) {
    detailMode.value = false
  }
  if (hasData.value) {
    currentBBox.value = NATION_BBOX
    render(true)
  } else {
    render(false)
  }
}

onMounted(async () => {
  // 地图 JSON 与 echarts 并行拉取，减少串行等待
  const [geo, echarts] = await Promise.all([
    fetch('/maps/china.json').then((r) => r.json()),
    import('echarts'),
  ])
  if (disposed || !el.value) return
  echarts.registerMap('china', geo)
  allProv.length = 0
  for (const f of geo.features || []) {
    const n = f.properties?.name
    if (n) allProv.push(n)
  }
  ready.value = true

  if (!el.value) return
  chart.value = echarts.init(el.value, undefined, { renderer: 'canvas' })
  chart.value.on('click', (params: any) => {
    if (params.seriesType === 'scatter' && params.data?.place) {
      emit('select', params.data.place)
      return
    }
    if (params.componentType !== 'geo') return
    const prov = normProv(params.name)
    // 只认「可达省」，点空白/不可达省不动作，避免误触
    if (!reachProvSet.value.has(prov)) return
    // 移动端只读：点省份只通知列表定位，地图自己不动
    if (props.readonly) {
      emit('selectProvince', prov)
      return
    }
    // 概览态点任意可达省份直接进明细，和按空格等价
    if (!detailMode.value && hasData.value) toggleDetail()
  })

  // 明细态的漫游限制：拖动/缩放后把中心点夹回可达包围盒，避免拖出到空白区
  chart.value.on('georoam', () => {
    if (!detailMode.value) return
    const c2 = chart.value
    if (!c2) return
    const opt: any = c2.getOption()
    const g = Array.isArray(opt.geo) ? opt.geo[0] : opt.geo
    const center = g?.center
    if (!center) return
    const b = reachBBox.value
    const [minX, minY] = [b[0][0], b[0][1]]
    const [maxX, maxY] = [b[1][0], b[1][1]]
    const cx = Math.min(maxX, Math.max(minX, center[0]))
    const cy = Math.min(maxY, Math.max(minY, center[1]))
    if (cx !== center[0] || cy !== center[1]) {
      c2.setOption({ geo: { center: [cx, cy] } } as any)
    }
  })
  render(false)

  ro = new ResizeObserver(() => chart.value?.resize())
  ro.observe(el.value)

  // 空格键：切换 概览 / 明细（输入框/按钮/弹层聚焦时不拦截）
  window.addEventListener('keydown', onSpace)
})

watch(
  () => [props.points, props.origin, props.maxMinutes, props.isochrones],
  () => {
    // 换城市/时长：回到概览并重新缓动聚焦
    detailMode.value = false
    // 只读模式不做视野缓动：那是每帧 setOption，移动端换档位会明显卡一下
    render(!props.readonly)
  },
  { deep: true },
)

// 只读模式切换聚焦省份：只重画站点层，视野不动
watch(
  () => props.focusProvince,
  () => {
    if (props.readonly) render(false)
  },
)

// 切主题：canvas 里的颜色是取出来就定死的，不会跟着 CSS 变，必须重画一遍。
// 这里不缓动——色调变化时视野也一起动，会让人以为查询重新跑了
watch(resolvedTheme, () => render(false))

// 生命周期钩子必须在 setup 同步阶段注册：onMounted 的 async 回调里 await 之后
// 再调 onBeforeUnmount 时已没有活动实例，钩子不会生效（监听器/观察器泄漏）
onBeforeUnmount(() => {
  disposed = true
  cancelAnimationFrame(rafId)
  ro?.disconnect()
  window.removeEventListener('keydown', onSpace)
  chart.value?.dispose()
})

// 导出地图快照（用于分享图），返回 PNG dataURL；没数据时返回 null
function exportImage(): string | null {
  const c = chart.value
  if (!c || !hasData.value) return null
  return c.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: cssVar('--paper') })
}

defineExpose({ resetView, exportImage, toggleDetail })
</script>

<template>
  <div class="map-wrap">
    <div ref="el" class="map-canvas"></div>

    <div v-if="ready && !hasData && !readonly" class="map-empty">
      <div class="hint">选定城市与时长后，可达范围会画在这张图上</div>
    </div>

    <!-- 没有结果时不摆图例：一个写着"0 个省可抵达"的图例只会让人以为查失败了 -->
    <div v-if="!readonly && hasData" class="map-legend">
      <div v-if="!detailMode">可抵达省份</div>
      <div v-else>可直达车站</div>
      <div class="legend-row">
        <span class="swatch" :class="{ diamond: detailMode }" :style="{ background: swatchColor }"></span>
        <span v-if="!detailMode">{{ provAgg.length }} 个省可抵达</span>
        <span v-else>{{ points.length }} 个车站</span>
      </div>
    </div>

    <div v-if="!readonly" class="map-actions">
      <button v-if="hasData" class="ghost-btn detail-btn" @click="toggleDetail">
        {{ detailMode ? '← 返回概览' : '查看明细' }}
        <span class="kbd-hint">空格</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.map-actions {
  position: absolute;
  right: 16px;
  top: 14px;
  display: flex;
  gap: 8px;
  align-items: center;
}
.detail-btn {
  position: static;
  padding: 6px 12px;
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.kbd-hint {
  font-size: 10px;
  opacity: 0.55;
  border: 1px solid currentColor;
  border-radius: 3px;
  padding: 0 4px;
  line-height: 1.4;
}
</style>
