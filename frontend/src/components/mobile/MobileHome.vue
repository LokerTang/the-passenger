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
      <p class="hint">只看 {{ hours }} 小时内能直达的地方</p>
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
/* 平面纸底：不铺装饰性渐变，靠留白和一条分隔线立住版面 */
.home {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 0 22px calc(14px + env(safe-area-inset-bottom));
  padding-top: calc(16px + env(safe-area-inset-top));
  overflow-y: auto;
  background: var(--paper);
}
.head {
  flex: none;
  padding: 8px 0 18px;
  border-bottom: 1px solid var(--line);
}
.m-brand {
  font-family: var(--serif);
  font-size: 24px;
  font-weight: 500;
  letter-spacing: 0.14em;
  color: var(--ink);
}
.tagline {
  margin-top: 6px;
  font-size: 12.5px;
  color: var(--muted);
  letter-spacing: 0.03em;
}
/*
 * 表单紧接标题往下排，不再垂直居中：居中会把大片空白塞在标题和第一个区块之间，
 * 读起来像页面没加载完。底部留白交给下面的弹性占位，主按钮始终贴着拇指。
 */
.body {
  flex: 1 1 auto;
  display: flex;
  flex-direction: column;
  /* 两块表单紧挨着排（它们是一件事），空白统一落在表单与主按钮之间：
     拆分同等重要的两个字段，会让人以为中间漏了内容 */
  justify-content: flex-start;
  gap: 26px;
  padding: 28px 0 0;
  min-height: 0;
}
/* 主按钮固定在底部（拇指够得到），上面压一条细线，让中间的空白显得是有意的 */
.foot {
  flex: none;
  margin-top: auto;
  padding-top: 20px;
  border-top: 1px solid var(--line);
}
.block {
  margin: 0;
}
.label {
  display: block;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--muted);
  letter-spacing: 0.08em;
  margin-bottom: 10px;
}
.city-btn {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  width: 100%;
  padding: 15px 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper-2);
  cursor: pointer;
  text-align: left;
}
.city-btn:active {
  background: #f5f3ec;
}
.city-name {
  font-family: var(--serif);
  font-size: 21px;
  color: var(--ink);
  letter-spacing: 0.03em;
}
.city-act {
  font-size: 11.5px;
  color: var(--muted);
  letter-spacing: 0.04em;
}
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.chip {
  padding: 7px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
  transition: border-color 0.15s, background 0.15s, color 0.15s;
}
.chip:active {
  border-color: var(--ink-2);
}
/* 选中态用墨色：红色只留给"可达、车程、票价"这些数据 */
.chip.on {
  border-color: var(--ink);
  background: var(--ink);
  color: var(--bar-ink);
}
.seg {
  display: flex;
  gap: 4px;
  padding: 3px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--paper-2);
}
.seg-btn {
  flex: 1;
  padding: 11px 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ink-2);
  font-size: 13.5px;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
}
.seg-btn.on {
  background: var(--ink);
  color: var(--bar-ink);
  font-weight: 600;
}
.hint {
  margin: 9px 0 0;
  font-size: 11.5px;
  color: var(--muted);
  letter-spacing: 0.02em;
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
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--ink-2);
  font-size: 12.5px;
  cursor: pointer;
}

.resume:active {
  background: var(--paper-2);
}
.go {
  width: 100%;
  padding: 16px;
  border: 0;
  border-radius: var(--radius-sm);
  background: var(--ink);
  color: var(--bar-ink);
  font-size: 14.5px;
  letter-spacing: 0.16em;
  cursor: pointer;
  transition: background 0.15s, transform 0.12s;
}

.go:active:not(:disabled) {
  transform: translateY(1px);
  background: #24312b;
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
  font-size: 11px;
  color: var(--muted);
  letter-spacing: 0.06em;
}
.dr-meta {
  font-size: 10.5px;
  color: var(--muted);
  opacity: 0.85;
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
