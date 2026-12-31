<script setup lang="ts">
/**
 * 周末去哪儿（盲盒）抽屉：桌面居中弹层、移动端底部抽屉（同一个组件）。
 * 只展示当前主选一张卡，没有备选；所有数据来自离线静态包。
 */
import { ref } from 'vue'
import type { BlindDraw } from '../blindBox'

const props = defineProps<{
  open: boolean
  drawing: boolean
  error: string
  notice: string
  draw: BlindDraw | null
  origin: string
  hours: number
  date: string
  favorite: boolean
  visited: boolean
  shareLink: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'next'): void
  (e: 'step-date', delta: number): void
  (e: 'view'): void
  (e: 'toggle-fav'): void
  (e: 'toggle-visited'): void
}>()

const copied = ref(false)

function fmtMinutes(m: number): string {
  const h = Math.floor(m / 60)
  const mm = m % 60
  if (!h) return `${mm} 分`
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}

async function copyLink(): Promise<void> {
  if (!props.shareLink) return
  let ok = false
  try {
    await navigator.clipboard.writeText(props.shareLink)
    ok = true
  } catch {
    try {
      const ta = document.createElement('textarea')
      ta.value = props.shareLink
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      ok = document.execCommand('copy')
      document.body.removeChild(ta)
    } catch {
      ok = false
    }
  }
  if (ok) {
    copied.value = true
    setTimeout(() => (copied.value = false), 1800)
  }
}
</script>

<template>
  <Transition name="blind">
    <div v-if="open" class="blind-mask" @click.self="emit('close')">
      <div class="blind-panel" role="dialog" aria-modal="true" aria-label="周末去哪儿">
        <div class="bar"><span></span></div>
        <div class="head">
          <div>
            <h3>周末去哪儿</h3>
            <p class="sub">{{ origin }} 出发 · {{ hours }} 小时以内 · 随机翻一个小地方</p>
          </div>
          <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
        </div>

        <div class="daybar">
          <button class="daybtn" aria-label="前一天" @click="emit('step-date', -1)">‹</button>
          <span class="daytext">{{ date }}</span>
          <button class="daybtn" aria-label="后一天" @click="emit('step-date', 1)">›</button>
        </div>

        <p v-if="notice" class="notice">{{ notice }}</p>

        <div v-if="drawing" class="state">正在翻地图…</div>
        <div v-else-if="error" class="state error">
          {{ error }}
          <button class="ghost small" @click="emit('next')">再试一次</button>
        </div>

        <div v-else-if="draw" class="card">
          <div class="tags">
            <span class="tag">{{
              draw.candidate.countyLike
                ? '县城'
                : draw.candidate.county === draw.candidate.city
                  ? '城市'
                  : '市辖区'
            }}</span>
            <span v-if="!draw.candidate.direct" class="tag est">中转估算</span>
            <span v-if="visited" class="tag done">已去过</span>
            <span v-if="draw.widenedTo > draw.widenedFrom" class="tag">
              已放宽到 {{ draw.widenedTo }} 小时
            </span>
          </div>
          <h4>{{ draw.candidate.county }}</h4>
          <p class="where">{{ draw.candidate.province }} · {{ draw.candidate.city }}</p>

          <div class="meta-grid">
            <div>
              <span>车程</span>
              <b>{{ fmtMinutes(draw.candidate.minutes) }}</b>
            </div>
            <div>
              <span>票价</span>
              <b>{{ draw.candidate.price != null ? `¥${draw.candidate.price} 起` : '—' }}</b>
            </div>
            <div v-if="draw.candidate.direct">
              <span>车次</span>
              <b>{{ draw.candidate.trains ? `${draw.candidate.trains} 班/日` : '—' }}</b>
            </div>
            <div v-if="draw.candidate.direct && draw.candidate.firstDep">
              <span>首末班</span>
              <b>{{ draw.candidate.firstDep }} / {{ draw.candidate.lastDep || '—' }}</b>
            </div>
          </div>

          <p v-if="draw.candidate.direct" class="station">
            到达站：{{ draw.candidate.station }}
          </p>
          <p v-else class="station">
            一次中转：经 {{ draw.candidate.hub || '枢纽' }}（{{ draw.candidate.hubStation || '—' }}）
            <template v-if="draw.candidate.transferWait"> · 换乘约 {{ draw.candidate.transferWait }} 分</template>
          </p>

          <p v-if="draw.relaxedVisited" class="hint">去过的地方太多，本次先不避开</p>

          <p class="ref">
            数据参考 {{ draw.referenceDate || '—' }} · 离线估算；实时余票与票价请以 12306 为准。
          </p>

          <div class="actions">
            <button class="blind-primary" :disabled="drawing" @click="emit('next')">换一个</button>
            <button class="ghost" @click="emit('view')">看看车次</button>
          </div>
          <div class="sub-actions">
            <button class="ghost small" @click="emit('toggle-fav')">
              {{ favorite ? '★ 已收藏' : '☆ 收藏' }}
            </button>
            <button class="ghost small" @click="emit('toggle-visited')">
              {{ visited ? '✓ 已去过' : '+ 标记去过' }}
            </button>
            <button class="ghost small" :disabled="!shareLink" @click="copyLink">
              {{ copied ? '已复制链接' : '分享' }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.blind-mask {
  position: fixed;
  inset: 0;
  z-index: 80;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(12, 16, 14, 0.46);
}
.blind-panel {
  width: min(430px, 100%);
  max-height: 88vh;
  overflow-y: auto;
  padding: 20px 22px 22px;
  border: 1px solid var(--line);
  border-radius: 14px;
  background: var(--paper);
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.18);
}
.bar {
  display: none;
}
.head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.head h3 {
  margin: 0 0 5px;
  font-family: var(--serif);
  font-size: 19px;
  font-weight: 500;
  letter-spacing: 0.06em;
  color: var(--ink);
}
.sub {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--muted);
}
.x {
  padding: 4px 6px;
  border: 0;
  background: transparent;
  color: var(--muted);
  font-size: 15px;
  cursor: pointer;
}
.daybar {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 16px;
  margin: 14px 0 4px;
}
.daybtn {
  width: 28px;
  height: 28px;
  border: 1px solid var(--line);
  border-radius: 50%;
  background: var(--paper-2);
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1;
  cursor: pointer;
}
.daytext {
  min-width: 104px;
  text-align: center;
  font-size: 13px;
  letter-spacing: 0.04em;
  color: var(--ink-2);
}
.notice {
  margin: 8px 0 0;
  font-size: 12px;
  color: var(--accent);
  text-align: center;
}
.state {
  padding: 34px 0 18px;
  text-align: center;
  font-size: 13px;
  color: var(--muted);
}
.state.error {
  color: var(--accent);
  line-height: 1.7;
}
.card {
  margin-top: 14px;
  padding: 18px 18px 16px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--paper-2);
}
.tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}
.tag {
  padding: 2px 7px;
  border: 1px solid var(--line-strong);
  border-radius: 3px;
  font-size: 10.5px;
  letter-spacing: 0.04em;
  color: var(--ink-2);
  background: var(--paper);
}
.tag.est {
  border-color: var(--accent);
  color: var(--accent);
}
.tag.done {
  color: var(--muted);
  border-style: dashed;
}
.card h4 {
  margin: 0;
  font-family: var(--serif);
  font-size: 27px;
  font-weight: 500;
  letter-spacing: 0.06em;
  color: var(--ink);
}
.where {
  margin: 5px 0 0;
  font-size: 12.5px;
  color: var(--muted);
  letter-spacing: 0.03em;
}
.meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px 14px;
  margin: 15px 0 0;
}
.meta-grid > div {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: 8px;
  border-top: 1px solid var(--line);
}
.meta-grid span {
  font-size: 10.5px;
  color: var(--muted);
  letter-spacing: 0.06em;
}
.meta-grid b {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
}
.station {
  margin: 11px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ink-2);
}
.hint {
  margin: 8px 0 0;
  font-size: 11.5px;
  color: var(--warn-text);
}
.ref {
  margin: 8px 0 0;
  font-size: 11px;
  line-height: 1.6;
  color: var(--muted);
}
.actions {
  display: grid;
  grid-template-columns: 1.2fr 1fr;
  gap: 8px;
  margin-top: 14px;
}
.blind-primary {
  padding: 12px 10px;
  border: 0;
  border-radius: var(--radius-sm);
  background: var(--control);
  color: var(--control-ink);
  font-size: 13.5px;
  letter-spacing: 0.12em;
  cursor: pointer;
}
.blind-primary:active:not(:disabled) {
  background: var(--control-press);
}
.blind-primary:disabled {
  opacity: 0.6;
  cursor: default;
}
.ghost {
  padding: 11px 10px;
  border: 1px solid var(--control);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--control);
  font-size: 13px;
  letter-spacing: 0.08em;
  cursor: pointer;
}
.ghost:active {
  background: var(--hover);
}
.ghost.small {
  padding: 7px 9px;
  font-size: 11.5px;
  letter-spacing: 0.03em;
  border-color: var(--line-strong);
  color: var(--ink-2);
}
.ghost:disabled {
  opacity: 0.5;
  cursor: default;
}
.sub-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

/* 移动端：底部抽屉（与 MobileAppearanceSheet 一致的手感） */
@media (max-width: 860px) {
  .blind-mask {
    align-items: flex-end;
    padding: 0;
  }
  .blind-panel {
    width: 100%;
    max-height: 88vh;
    padding: 6px 18px calc(18px + env(safe-area-inset-bottom));
    border-radius: 14px 14px 0 0;
    border-left: 0;
    border-right: 0;
    border-bottom: 0;
  }
  .bar {
    display: flex;
    justify-content: center;
    padding: 6px 0 2px;
  }
  .bar span {
    width: 38px;
    height: 4px;
    border-radius: 2px;
    background: var(--line-strong);
  }
  .head {
    padding-top: 6px;
  }
}

.blind-enter-active,
.blind-leave-active {
  transition: opacity 0.16s ease;
}
.blind-enter-from,
.blind-leave-to {
  opacity: 0;
}
@media (prefers-reduced-motion: reduce) {
  .blind-enter-active,
  .blind-leave-active {
    transition: none;
  }
}
</style>
