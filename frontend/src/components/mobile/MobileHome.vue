<script setup lang="ts">
/**
 * 移动端查询页：只放「查什么」，不放结果。
 *
 * 之前移动端是桌面 DOM 的压缩版 —— 顶栏塞着车站数/缓存条数这类开发信息，
 * 表单折叠成一行，地图占掉 38vh 却没有内容。这里重做成三段式：
 * 出发地 → 时长 → 查询，全部落在大拇指够得到的下半屏。
 */
defineProps<{
  origin: string
  hours: number
  busy: boolean
  error: string
  notice: string
  cityCount: number
  generatedAt: string
  dataSummary: string
  hasDataUpdate: boolean
  hasLast: boolean
  lastLabel: string
}>()

const emit = defineEmits<{
  (e: 'search'): void
  (e: 'pick', city: string): void
  (e: 'set-hours', h: number): void
  (e: 'open-picker'): void
  (e: 'open-data'): void
  (e: 'resume'): void
}>()

const QUICK = ['深圳', '广州', '北京', '上海', '杭州', '成都']

function radius(h: number): number {
  return Math.round(h * 210 * 1.3)
}
</script>

<template>
  <div class="home">
    <header class="head">
      <div class="m-brand">高铁旅人</div>
      <div class="tagline">{{ hours }} 小时高铁圈，看看能去哪儿</div>
    </header>

    <div class="body">
    <section class="block">
      <label class="label">从哪里出发？</label>
      <button class="city-btn" @click="emit('open-picker')">
        <span class="city-name">{{ origin || '选择城市' }}</span>
        <span class="city-act">更换</span>
      </button>
      <div class="chips">
        <button
          v-for="c in QUICK"
          :key="c"
          class="chip"
          :class="{ on: origin === c }"
          @click="emit('pick', c)"
        >
          {{ c }}
        </button>
      </div>
    </section>

    <section class="block">
      <label class="label">多久能到？</label>
      <div class="seg">
        <button
          v-for="h in [1, 2, 3, 4, 5]"
          :key="h"
          class="seg-btn"
          :class="{ on: hours === h }"
          @click="emit('set-hours', h)"
        >
          {{ h }}h
        </button>
      </div>
      <p class="hint">{{ hours }} 小时以内 ≈ {{ radius(hours) }} 公里半径参与筛选</p>
    </section>
    </div>

    <div class="foot">

    <p v-if="error" class="msg err">{{ error }}</p>
    <p v-else-if="notice" class="msg">{{ notice }}</p>

    <button v-if="hasLast" class="resume" @click="emit('resume')">
      继续查看 {{ lastLabel }} ›
    </button>

    <button class="go" :disabled="busy" @click="emit('search')">
      {{ busy ? '正在打开…' : '看看能去哪儿' }}
    </button>

    </div>

    <button class="data-row" @click="emit('open-data')">
      <span class="dr-main">
        <span class="dr-label">离线数据</span>
        <span class="dr-meta">{{ dataSummary || `已覆盖 ${cityCount} 城` }}</span>
      </span>
      <span class="dr-right">
        <span v-if="hasDataUpdate" class="dr-dot">有新数据</span>
        <span class="dr-chev">›</span>
      </span>
    </button>
  </div>
</template>

<style scoped>
.home {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 0 20px calc(14px + env(safe-area-inset-bottom));
  padding-top: calc(14px + env(safe-area-inset-top));
  overflow-y: auto;
  background:
    radial-gradient(120% 60% at 50% 0%, rgba(180, 85, 45, 0.06), transparent 60%),
    var(--paper);
}
.head {
  padding: 6px 0 20px;
}
.m-brand {
  font-family: var(--serif);
  font-size: 22px;
  letter-spacing: 0.08em;
  color: var(--ink);
}
.tagline {
  margin-top: 5px;
  font-size: 12.5px;
  color: var(--muted);
  letter-spacing: 0.02em;
}
.body {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 22px;
  min-height: 0;
}
.foot {
  flex: none;
}
.block {
  margin: 0;
}
.label {
  display: block;
  font-size: 12px;
  color: var(--muted);
  letter-spacing: 0.06em;
  margin-bottom: 9px;
}
.city-btn {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  width: 100%;
  padding: 13px 14px;
  border: 1px solid var(--line-strong);
  border-radius: 12px;
  background: var(--paper-2);
  cursor: pointer;
  text-align: left;
}
.city-btn:active {
  background: var(--accent-soft);
}
.city-name {
  font-family: var(--serif);
  font-size: 20px;
  color: var(--ink);
  letter-spacing: 0.02em;
}
.city-act {
  font-size: 12px;
  color: var(--teal);
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}
.chip {
  padding: 6px 12px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: transparent;
  color: var(--ink-2);
  font-size: 12.5px;
  cursor: pointer;
}
.chip.on {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}
.seg {
  display: flex;
  gap: 6px;
  padding: 4px;
  border-radius: 12px;
  background: rgba(0, 0, 0, 0.035);
}
.seg-btn {
  flex: 1;
  padding: 10px 0;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--ink-2);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}
.seg-btn.on {
  background: var(--paper-2);
  color: var(--accent);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(60, 46, 30, 0.12);
}
.hint {
  margin: 8px 0 0;
  font-size: 11.5px;
  color: var(--muted);
}
.msg {
  margin: 0 0 10px;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--ink-2);
}
.msg.err {
  color: var(--accent);
}
.resume {
  width: 100%;
  margin-bottom: 10px;
  padding: 11px;
  border: 1px dashed var(--line-strong);
  border-radius: 10px;
  background: transparent;
  color: var(--ink-2);
  font-size: 12.5px;
  cursor: pointer;
}
.go {
  width: 100%;
  padding: 15px;
  border: 0;
  border-radius: 13px;
  background: linear-gradient(180deg, #c2612f, #a94b26);
  color: #fff;
  font-size: 15.5px;
  letter-spacing: 0.1em;
  cursor: pointer;
  box-shadow: 0 6px 16px rgba(169, 75, 38, 0.25);
}
.go:disabled {
  opacity: 0.65;
  cursor: default;
}
.data-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  margin-top: 12px;
  padding: 9px 2px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.dr-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.dr-label {
  font-size: 11.5px;
  color: var(--ink-2);
}
.dr-meta {
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dr-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
}
.dr-dot {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--teal);
  color: #fff;
  font-size: 10.5px;
}
.dr-chev {
  color: var(--muted);
  font-size: 15px;
}
</style>
