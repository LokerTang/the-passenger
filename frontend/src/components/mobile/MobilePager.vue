<script setup lang="ts">
/**
 * 上下两页容器（查询页 / 结果页）。
 *
 * 为什么不用原生 scroll-snap：结果页内部有独立滚动的长列表，原生嵌套滚动在
 * Android WebView 上会和下拉手势抢事件，出现「拉不动」或「一拉就跳页」。
 * 这里改成受控位移 —— 只用 transform / opacity，GPU 合成，不触发布局。
 *
 * 手势：
 *   下拉（列表在顶部时）→ 结果页跟随手指下移，超过 22% 屏高松手回查询页
 *   左滑（首帧方向明确）→ 结果页跟随左移，超过 30% 宽度或速度够快就返回
 * 方向锁保证「看长列表时纵向滑动不会误退出」。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ (e: 'close'): void }>()

const rootEl = ref<HTMLDivElement | null>(null)
const resultsEl = ref<HTMLDivElement | null>(null)

/** 拖动中的位移：dy ≥ 0（下拉）、dx ≤ 0（左滑） */
const dy = ref(0)
const dx = ref(0)
/** 拖动中关掉 transition，松手再打开，避免跟手时被过渡拖慢 */
const dragging = ref(false)
/** 拖动进度 0~1，用来同步查询页的上移与变暗 */
const dragProgress = ref(1)

let vw = 0
let vh = 0

function measure(): void {
  vw = window.innerWidth
  vh = window.innerHeight
}

const CLOSE_RATIO = 0.22
const SWIPE_RATIO = 0.3
const SWIPE_VELOCITY = 0.5 // px/ms

interface Track {
  id: number
  x0: number
  y0: number
  t0: number
  scroll0: number
  mode: 'none' | 'pull' | 'swipe' | 'lock'
  lastX: number
  lastY: number
  lastT: number
}
let track: Track | null = null

/** 结果页里的滚动容器（由 MobileResults 打上 data-pager-scroll） */
function scroller(): HTMLElement | null {
  return resultsEl.value?.querySelector('[data-pager-scroll]') as HTMLElement | null
}

function resetDrag(): void {
  dy.value = 0
  dx.value = 0
  dragProgress.value = props.open ? 1 : 0
  dragging.value = false
}

function onDown(e: PointerEvent): void {
  if (!props.open || e.button !== 0) return
  // 只排除「真正的输入控件」：列表里的省行/市行也是 button，
  // 如果一并排除，用户在列表上往下拉就再也返回不了。
  // 拖拽超过阈值时浏览器不会补发 click，所以从按钮起手是安全的。
  const target = e.target as HTMLElement | null
  if (target && target.closest('input, textarea, select, a[href], [data-noswipe]')) return
  const sc = scroller()
  track = {
    id: e.pointerId,
    x0: e.clientX,
    y0: e.clientY,
    t0: performance.now(),
    scroll0: sc ? sc.scrollTop : 0,
    mode: 'none',
    lastX: e.clientX,
    lastY: e.clientY,
    lastT: performance.now(),
  }
}

function onMove(e: PointerEvent): void {
  const t = track
  if (!t || e.pointerId !== t.id) return
  const ddx = e.clientX - t.x0
  const ddy = e.clientY - t.y0
  const adx = Math.abs(ddx)
  const ady = Math.abs(ddy)

  if (t.mode === 'none') {
    if (adx < 6 && ady < 6) return
    // 列表还能往上滚时，纵向下拉交给原生滚动
    if (ady >= adx && ddy > 0 && t.scroll0 <= 0) t.mode = 'pull'
    else if (adx > ady && adx / (adx + ady) > 0.6 && ddx < 0) t.mode = 'swipe'
    else t.mode = 'lock'
    if (t.mode === 'pull' || t.mode === 'swipe') {
      dragging.value = true
      try {
        e.target instanceof Element && (e.target as Element).setPointerCapture?.(e.pointerId)
      } catch {
        /* 指针捕获失败不影响后续事件 */
      }
    }
  }

  t.lastX = e.clientX
  t.lastY = e.clientY
  t.lastT = performance.now()

  if (t.mode === 'pull') {
    e.preventDefault()
    dy.value = Math.max(0, ddy * 0.62) // 阻尼，拉起来有「橡皮筋」手感
    dragProgress.value = Math.max(0, 1 - dy.value / vh)
  } else if (t.mode === 'swipe') {
    e.preventDefault()
    dx.value = Math.min(0, ddx * 0.85)
    dragProgress.value = Math.max(0, 1 - Math.abs(dx.value) / vw)
  }
}

function onUp(e: PointerEvent): void {
  const t = track
  if (!t || e.pointerId !== t.id) return
  track = null
  if (!dragging.value) return

  const dt = Math.max(1, performance.now() - t.lastT)
  const vx = (e.clientX - t.lastX) / dt
  const vy = (e.clientY - t.lastY) / dt

  const shouldClose =
    (t.mode === 'pull' && dy.value > vh * CLOSE_RATIO) ||
    (t.mode === 'swipe' && (Math.abs(dx.value) > vw * SWIPE_RATIO || vx < -SWIPE_VELOCITY))

  // 先回弹/落位，再决定是否切页，避免「拖到一半突然瞬移」
  dy.value = 0
  dx.value = 0
  dragging.value = false
  dragProgress.value = 1

  if (shouldClose) emit('close')
}

function onCancel(): void {
  track = null
  dy.value = 0
  dx.value = 0
  dragging.value = false
  dragProgress.value = props.open ? 1 : 0
}

watch(
  () => props.open,
  (v) => {
    if (!v) {
      dy.value = 0
      dx.value = 0
    }
    dragProgress.value = v ? 1 : 0
  },
)

const resultsStyle = computed(() => {
  // 关闭态用百分比而不是 px：vh 要等挂载后测量，首次渲染时是 0，
  // 用 px 会让结果页在第一帧就露出来（踩过）
  const y = dragging.value ? `${dy.value}px` : props.open ? '0px' : '100%'
  const x = dragging.value ? `${dx.value}px` : '0px'
  return {
    transform: `translate3d(${x}, ${y}, 0)`,
    transition: dragging.value
      ? 'none'
      : 'transform 300ms cubic-bezier(0.22, 0.61, 0.36, 1)',
  }
})

const homeStyle = computed(() => {
  const p = props.open ? dragProgress.value : 0
  return {
    transform: `translate3d(0, ${-12 * p}%, 0) scale(${1 - 0.03 * p})`,
    opacity: String(1 - 0.35 * p),
    transition: dragging.value ? 'none' : 'transform 300ms cubic-bezier(0.22, 0.61, 0.36, 1), opacity 300ms',
  }
})

onMounted(() => {
  measure()
  window.addEventListener('resize', measure)
  const el = resultsEl.value
  if (!el) return
  el.addEventListener('pointerdown', onDown)
  el.addEventListener('pointermove', onMove, { passive: false })
  el.addEventListener('pointerup', onUp)
  el.addEventListener('pointercancel', onCancel)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', measure)
  const el = resultsEl.value
  if (!el) return
  el.removeEventListener('pointerdown', onDown)
  el.removeEventListener('pointermove', onMove)
  el.removeEventListener('pointerup', onUp)
  el.removeEventListener('pointercancel', onCancel)
})
</script>

<template>
  <div ref="rootEl" class="pager" :class="{ open }">
    <div class="page page-home" :style="homeStyle">
      <slot name="home" />
    </div>
    <div ref="resultsEl" class="page page-results" :style="resultsStyle">
      <slot name="results" />
    </div>
  </div>
</template>

<style scoped>
.pager {
  position: fixed;
  inset: 0;
  overflow: hidden;
  background: var(--paper, #fbf8f3);
}
.page {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  will-change: transform, opacity;
}
.page-results {
  transform: translate3d(0, 100%, 0);
  background: var(--paper, #fbf8f3);
  box-shadow: 0 -8px 24px rgba(40, 32, 24, 0.12);
}
@media (prefers-reduced-motion: reduce) {
  .page,
  .page-home,
  .page-results {
    transition: none !important;
  }
}
</style>
