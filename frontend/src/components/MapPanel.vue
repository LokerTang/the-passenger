<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
// echarts 体积大且只在挂载后才需要，改成动态 import 拆成独立 chunk，
// 首屏不必等它下载/解析（type-only 导入不参与打包）。
import type { ECharts } from 'echarts'
import type { ReachResult } from '../api'

const props = defineProps<{
  points: ReachResult['points']
  origin: { name: string; lng: number; lat: number } | null
  maxMinutes: number
  activePlace: string | null
  isochrones?: ReachResult['isochrones']
  /** 查询进行中：用渐进点先画出来，视野自动跟随但保持锁定 */
  live?: boolean
  /** 抽屉是否打开：关闭后需要重新移动指针才允许再次悬停触发 */
  drawerOpen?: boolean
}>()

const emit = defineEmits<{
  (e: 'select', place: string): void
  /** 悬停站点：父级据此展开侧边栏并展示该县天气 */
  (e: 'hover', place: string): void
}>()

const el = ref<HTMLDivElement | null>(null)
const chart = shallowRef<ECharts | null>(null)

// 悬停判定状态：指针位置、上次触发/关闭的基准、锁定期、停留计时器
let hoverPointer = { x: -999, y: -999 }
let hoverBaseline = { x: -999, y: -999 }
let hoverLockedUntil = 0
let hoverDwellTimer = 0
let elRef: HTMLDivElement | null = null
// 指针跟踪必须挂在 window 上：抽屉遮罩打开时地图收不到事件，
// 若只监听画布，关闭瞬间的坐标会停在旧站点，把「移回原站点」误判成没移动。
function trackPointer(e: MouseEvent) {
  if (!elRef) return
  const r = elRef.getBoundingClientRect()
  hoverPointer = { x: e.clientX - r.left, y: e.clientY - r.top }
}
const ready = ref(false)
const hasData = ref(false)

// 两种状态：概览（锁定视野，只看可达省份的淡色轮廓） / 明细（可漫游，只看红点车站）
const detailMode = ref(false)

const COLORS = ['#2f7f6f', '#5f9a63', '#a3ac4c', '#d9a441', '#c4552d']
// 概览用的淡色填充：低饱和、浅，避免大块浓色显得廉价
const LIGHT = ['#e3ece5', '#e8eedb', '#eef0d6', '#f3e8d4', '#f4e0d3']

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

// 按省聚合：每个省有多少可达站、最快多久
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

// 所有省份全量名（用于把不可达省份藏掉时逐一覆盖）
const allProv: string[] = []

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

function lightFor(minutes: number): string {
  const max = Math.max(props.maxMinutes, 60)
  const t = Math.min(1, Math.max(0, minutes / max))
  return LIGHT[Math.min(LIGHT.length - 1, Math.floor(t * LIGHT.length))]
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
  hasData.value = props.points.length > 0

  const aggMap = new Map(provAgg.value.map((a) => [a.prov, a]))
  const detail = detailMode.value && hasData.value
  // 查询进行中也先画红点（渐进），让用户看到结果一点点冒出来；此态仍锁定视野
  const showDots = detail || (!!props.live && hasData.value)

  // 省份着色
  // 概览：可达省淡色填充 + 省名；不可达省保持浅米色底（有地理参照，不喧宾夺主）
  // 明细：可达省淡色 + 省界；不可达省完全隐藏（透明），做到"停止渲染不可达省份"
  const regions = detail
    ? allProv.map((name) => {
        const a = aggMap.get(name)
        return a
          ? {
              name,
              itemStyle: { areaColor: lightFor(a.minMinutes), borderColor: '#cbbfa6', borderWidth: 0.8 },
              label: { show: true, formatter: name, color: '#6b6154', fontSize: 10 },
            }
          : {
              name,
              itemStyle: { areaColor: 'transparent', borderColor: 'transparent', borderWidth: 0 },
              label: { show: false },
            }
      })
    : provAgg.value.map((a) => ({
        name: a.prov,
        itemStyle: { areaColor: lightFor(a.minMinutes), borderColor: '#d3c7ae', borderWidth: 0.9 },
        label: {
          show: true,
          formatter: a.prov,
          color: '#5c5449',
          fontSize: 11,
          fontWeight: 'normal',
        },
      }))

  // 明细或查询中才画车站（纯红点，不再有等时圈彩圈）
  const scatter = showDots
    ? props.points.map((p) => ({
        name: p.name,
        value: [p.lng, p.lat, p.minutes],
        place: p.place,
        city: p.city,
        province: p.province,
        price: p.price,
        trains: p.trains,
        symbolSize: Math.min(13, 4.5 + Math.log2(p.trains + 1) * 2),
      }))
    : []

  const originSeries = props.origin
    ? [
        {
          type: 'effectScatter',
          coordinateSystem: 'geo',
          data: [[props.origin.lng, props.origin.lat]],
          rippleEffect: { scale: 2, brushType: 'stroke', period: 5 },
          symbolSize: 7,
          itemStyle: { color: '#b4552d', borderColor: '#fff', borderWidth: 2 },
          zlevel: 3,
          tooltip: { show: false },
        },
      ]
    : []

  c.setOption(
    {
      backgroundColor: 'transparent',
      geo: {
        map: 'china',
        roam: detail, // 概览锁定，禁止缩放拖动；明细允许自由漫游
        silent: false,
        aspectScale: 0.9,
        boundingCoords: detail ? reachBBox.value : currentBBox.value,
        regions,
        itemStyle: { areaColor: '#ece3d1', borderColor: '#c9b99b', borderWidth: 0.8 },
        emphasis: {
          itemStyle: { areaColor: '#ece3d1' },
          label: { show: false },
        },
        select: { disabled: true },
      },
      tooltip: {
        trigger: 'item',
        backgroundColor: 'rgba(255,253,249,0.97)',
        borderColor: '#ddd3c0',
        borderWidth: 1,
        padding: [9, 12],
        textStyle: { color: '#221f1b', fontSize: 12 },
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
              <div style="color:#867e73;font-size:11px;margin-top:2px">${where} · ${d.name || ''}</div>
              <div style="margin-top:6px">最快 <b>${dur}</b> · ${price} · ${trains}</div>`
          }
          if (!detail && p.componentType === 'geo') {
            const a = aggMap.get(p.name)
            if (!a) return ''
            return `<b style="font-family:serif;font-size:14px">${a.prov}</b>
              <div style="margin-top:4px;color:#867e73;font-size:11px">可直达 ${a.count} 站 · ${a.cities} 个市</div>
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
                  color: '#c4552d',
                  borderColor: 'rgba(255,255,255,0.85)',
                  borderWidth: 0.6,
                  shadowBlur: 3,
                  shadowColor: 'rgba(120,50,20,0.25)',
                },
                emphasis: {
                  scale: 1.7,
                  itemStyle: { color: '#9e3f1c', borderColor: '#221f1b', borderWidth: 1.2 },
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
  echarts.registerMap('china', geo)
  for (const f of geo.features || []) {
    const n = f.properties?.name
    if (n) allProv.push(n)
  }
  ready.value = true

  if (!el.value) return
  elRef = el.value
  chart.value = echarts.init(el.value, undefined, { renderer: 'canvas' })
  chart.value.on('click', (params: any) => {
    if (params.seriesType === 'scatter' && params.data?.place) {
      emit('select', params.data.place)
      return
    }
    // 概览态点任意可达省份直接进明细，和按空格等价；
    // 只认「可达省」，点空白/不可达省不动作，避免误触。
    if (params.componentType === 'geo' && !detailMode.value && hasData.value) {
      const prov = normProv(params.name)
      if (reachProvSet.value.has(prov)) toggleDetail()
    }
  })

  // ---- 悬停站点 → 父级展开侧边栏（展示该县天气）----
  //
  // 两个坑必须一起解决，否则会出现「关掉一个又自己跳出一个」：
  //   1. 只是划过不算：指针停留 320ms 才认，避免扫过地图时抽屉疯狂闪烁
  //   2. 关闭抽屉后要「真正移开」才允许再次触发：关闭按钮/点空白处关掉时，
  //      指针往往正压在另一个红点上，哪怕抖动 1px 也会立刻又弹一个
  window.addEventListener('mousemove', trackPointer, { passive: true })

  chart.value.on('mouseover', (params: any) => {
    if (params.seriesType !== 'scatter' || !params.data?.place) return
    const place = params.data.place
    window.clearTimeout(hoverDwellTimer)
    hoverDwellTimer = window.setTimeout(() => {
      if (Date.now() < hoverLockedUntil) return
      // 没真正移动过 → 视为遮挡解除/重绘造成的假悬停
      if (Math.hypot(hoverPointer.x - hoverBaseline.x, hoverPointer.y - hoverBaseline.y) < 25) return
      hoverBaseline = { ...hoverPointer }
      emit('hover', place)
    }, 320)
  })

  // 指针离开红点就取消待触发，避免「路过 A 停一下、却弹出 B」
  chart.value.on('mouseout', (params: any) => {
    if (params.seriesType === 'scatter') window.clearTimeout(hoverDwellTimer)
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

  const ro = new ResizeObserver(() => chart.value?.resize())
  ro.observe(el.value)
  onBeforeUnmount(() => ro.disconnect())

  // 空格键：切换 概览 / 明细（输入框聚焦时不拦截）
  window.addEventListener('keydown', onSpace)
  onBeforeUnmount(() => window.removeEventListener('keydown', onSpace))

  function onSpace(e: KeyboardEvent) {
    if (e.code !== 'Space' && e.key !== ' ') return
    const tag = document.activeElement?.tagName
    if (tag === 'INPUT' || tag === 'TEXTAREA') return
    e.preventDefault()
    toggleDetail()
  }
})

watch(
  () => [props.points, props.origin, props.maxMinutes, props.isochrones],
  () => {
    // 换城市/时长：回到概览并重新缓动聚焦
    detailMode.value = false
    render(true)
  },
  { deep: true },
)

// 抽屉关闭后：把基准设在「真实指针位置」并短暂上锁。
// 这一步是「关掉一个又弹出一个」的关键：关闭按钮/点空白处关掉时，
// 指针往往正压在另一个红点上，不重置基准就会立刻再次触发。
watch(
  () => props.drawerOpen,
  (open) => {
    if (open) return
    hoverBaseline = { ...hoverPointer }
    hoverLockedUntil = Date.now() + 300
    window.clearTimeout(hoverDwellTimer)
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('mousemove', trackPointer)
  cancelAnimationFrame(rafId)
  chart.value?.dispose()
})

// 导出地图快照（用于分享图），返回 PNG dataURL；没数据时返回 null
function exportImage(): string | null {
  const c = chart.value
  if (!c || !hasData.value) return null
  return c.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#f7f3ec' })
}

defineExpose({ resetView, exportImage, toggleDetail })
</script>

<template>
  <div class="map-wrap">
    <div ref="el" class="map-canvas"></div>

    <div v-if="ready && !hasData" class="map-empty">
      <div class="hint">选定出发城市与时长，看看能走多远</div>
      <div>结果会同时出现在这张地图上</div>
    </div>

    <div class="map-legend">
      <div v-if="!detailMode">可抵达省份</div>
      <div v-else>可直达车站（红点）</div>
      <div class="legend-row">
        <span class="swatch" :style="{ background: detailMode ? '#c4552d' : LIGHT[1] }"></span>
        <span v-if="!detailMode">{{ provAgg.length }} 个省可抵达</span>
        <span v-else>{{ points.length }} 个车站</span>
      </div>
    </div>

    <div class="map-actions">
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
