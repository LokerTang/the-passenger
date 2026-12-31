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
  /** 当前外观的中文名（日常 / 深色 / 跟随系统），只用来显示 */
  appearance: string
  /** 原生 APK 才允许自助更新离线数据包；网页 PWA 只展示当前版本，不给入口 */
  canUpdateData: boolean
  /** 应用版本号（Android 原生壳里可从系统读到真实安装版本） */
  appVersion: string
  /** 远端 version.json 表明有新的 APK（首页仅点亮红点） */
  hasAppUpdate: boolean
  /** 仅原生 APK 展示「应用版本」入口；网页 PWA 不展示 */
  canUpdateApp: boolean
  /** 周末去哪儿：是否避开去过的县（偏好设置里开关，默认关） */
  blindAvoid: boolean
}>()

const emit = defineEmits<{
  (e: 'search'): void
  (e: 'pick', city: string): void
  (e: 'set-hours', h: number): void
  (e: 'open-picker'): void
  (e: 'open-data'): void
  (e: 'open-app-update'): void
  (e: 'resume'): void
  (e: 'open-appearance'): void
  (e: 'open-blindbox'): void
  (e: 'open-prefs'): void
}>()

// 两行 × 5 个：第一行保留原有六城里的前五，第二行收尾 + 四个新城市
const QUICK = ['深圳', '广州', '北京', '上海', '杭州', '成都', '邵阳', '常州', '西安', '青岛']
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

    <!--
      表单与主按钮之间本来是一大片空的。把「本机还有什么」塞进去做成一张卡：
      离线数据（版本 + 城市数）和上次查询，都是配角，不该跟主按钮抢位置。
      贴在空白底部而不是紧挨表单，是为了让底部的「卡 + 按钮」成为一簇，
      上面的留白才像有意留的，不像页面没加载完。
    -->
    <section class="meta">
      <button v-if="canUpdateData" class="meta-row" @click="emit('open-data')">
        <span class="mr-key">离线数据</span>
        <span v-if="hasDataUpdate" class="mr-flag">有新数据</span>
        <span class="mr-val">{{ dataSummary || `已覆盖 ${cityCount} 城` }}</span>
        <span class="mr-chev">›</span>
      </button>
      <div v-else class="meta-row static">
        <span class="mr-key">离线数据</span>
        <span class="mr-val">{{ dataSummary || `已覆盖 ${cityCount} 城` }}</span>
      </div>
      <button v-if="canUpdateApp" class="meta-row" @click="emit('open-app-update')">
        <span class="mr-key">应用版本</span>
        <span v-if="hasAppUpdate" class="mr-flag">有新版本</span>
        <span class="mr-val">v{{ appVersion }}</span>
        <span class="mr-chev">›</span>
      </button>
      <button v-if="hasLast" class="meta-row" @click="emit('resume')">
        <span class="mr-key">最近查询</span>
        <span class="mr-val">{{ lastLabel }}</span>
        <span class="mr-chev">›</span>
      </button>
      <button class="meta-row" @click="emit('open-appearance')">
        <span class="mr-key">外观</span>
        <span class="mr-val">{{ appearance }}</span>
        <span class="mr-chev">›</span>
      </button>
      <button class="meta-row" @click="emit('open-prefs')">
        <span class="mr-key">偏好</span>
        <span class="mr-val">周末去哪儿：{{ blindAvoid ? '避开去过' : '不避开去过' }}</span>
        <span class="mr-chev">›</span>
      </button>
    </section>
    </div>

    <div class="foot">

    <p v-if="error" class="msg err">{{ error }}</p>
    <p v-else-if="notice" class="msg">{{ notice }}</p>

    <button class="go" :disabled="busy" @click="emit('search')">
      {{ busy ? '正在打开…' : '看看能去哪儿' }}
    </button>
    <button class="go blind-go" :disabled="busy" @click="emit('open-blindbox')">周末去哪儿</button>

    </div>
  </div>
</template>

<style scoped>
/* 平面纸底：不铺装饰性渐变，靠留白和一条分隔线立住版面 */
.home {
  display: flex;
  flex-direction: column;
  height: 100%;
  padding: 0 22px calc(10px + env(safe-area-inset-bottom));
  padding-top: calc(10px + env(safe-area-inset-top));
  overflow-y: auto;
  background: var(--paper);
}
.head {
  flex: none;
  padding: 4px 0 10px;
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
  /* 只伸不缩：横屏时可用高度只有 390，一缩页面的块就会溢出到按钮下面叠住
     （实测 844x390 里「3h」那一行被按钮盖掉）。让它保持内容高度，交给外层滚动 */
  flex: 1 0 auto;
  display: flex;
  flex-direction: column;
  /* 两块表单紧挨着排（它们是一件事），空白统一落在表单与主按钮之间：
     拆分同等重要的两个字段，会让人以为中间漏了内容 */
  justify-content: flex-start;
  gap: 16px;
  padding: 14px 0 0;
  min-height: 0;
}
/* 主按钮固定在底部（拇指够得到）。上面不再压分隔线：本机信息卡已经是一条边，
 * 卡下面再来一条细线会变成两层边界，看着像两张卡片叠在一起 */
.foot {
  flex: none;
  margin-top: auto;
  padding-top: 10px;
}
.block {
  margin: 0;
  padding: 0;
  /* 横屏（可用高度只有 390）时 flex 会把这两块压扁，压到 2px 什么都不剩。
     让它们保持自身高度、由外层滚动，而不是被挤 */
  flex: none;
}
.label {
  display: block;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--muted);
  letter-spacing: 0.08em;
  margin-bottom: 8px;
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
  background: var(--hover);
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
/* 固定 5 列 × 2 行：10 个快捷城市在窄屏上也排得整齐，不会挤成一行或折出尾巴 */
.chips {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 6px;
  margin-top: 10px;
}
.chip {
  min-width: 0;
  padding: 8px 0;
  text-align: center;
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
/* 选中态用控件色：红色只留给"可达、车程、票价"这些数据 */
.chip.on {
  border-color: var(--control);
  background: var(--control);
  color: var(--control-ink);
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
  background: var(--control);
  color: var(--control-ink);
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
.go {
  width: 100%;
  padding: 14px;
  border: 0;
  border-radius: var(--radius-sm);
  background: var(--control);
  color: var(--control-ink);
  font-size: 14.5px;
  letter-spacing: 0.16em;
  cursor: pointer;
  transition: background 0.15s, transform 0.12s;
}

.go:active:not(:disabled) {
  transform: translateY(1px);
  background: var(--control-press);
}
.go:disabled {
  opacity: 0.65;
  cursor: default;
}
/* 次级按钮「周末去哪儿」：与主按钮反色（浅底深字 + 描边），不与主按钮抢注意力 */
.blind-go {
  margin-top: 6px;
  border: 1px solid var(--control);
  background: var(--control-ink);
  color: var(--control);
}
.blind-go:active:not(:disabled) {
  transform: translateY(1px);
  background: var(--paper-2);
}
/* 本机信息卡：1px 描边 + 纸底，不用投影；两行之间只隔一条发丝线 */
.meta {
  flex: none;
  margin-top: auto;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper-2);
  overflow: hidden;
}
.meta-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 9px 14px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.meta-row + .meta-row {
  border-top: 1px solid var(--line);
}
/* 网页 PWA：只展示版本信息，不是入口 */
.meta-row.static,
.meta-row.static:active {
  background: transparent;
  cursor: default;
}
.meta-row:active {
  background: var(--hover);
}
.mr-key {
  flex: none;
  font-size: 11.5px;
  color: var(--muted);
  letter-spacing: 0.06em;
}
/* 有新数据：描边小签，红色只用来指「这里值得点」，不铺底色 */
.mr-flag {
  flex: none;
  padding: 1px 6px;
  border: 1px solid var(--accent);
  border-radius: 3px;
  color: var(--accent);
  font-size: 10px;
  letter-spacing: 0.04em;
}
.mr-val {
  margin-left: auto;
  min-width: 0;
  font-size: 12.5px;
  color: var(--ink-2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mr-chev {
  flex: none;
  color: var(--muted);
  font-size: 15px;
}
</style>
