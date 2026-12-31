<script setup lang="ts">
/**
 * 移动端「偏好」抽屉：目前只有「周末去哪儿避开去过的县」一项（本地 localStorage 偏好）。
 * 桌面端同名开关在 SettingsPanel 里。
 */
defineProps<{
  open: boolean
  avoidVisited: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'toggle-avoid'): void
}>()
</script>

<template>
  <Transition name="sheet">
    <div v-if="open" class="mask" @click.self="emit('close')">
      <div class="panel">
        <div class="bar"><span></span></div>
        <div class="head">
          <div>
            <h3>偏好</h3>
            <p class="sub">只影响「周末去哪儿」随机推荐，可随时开关。</p>
          </div>
          <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
        </div>
        <button class="opt" role="switch" :aria-checked="avoidVisited" @click="emit('toggle-avoid')">
          <span class="opt-text">
            <span class="opt-name">避开去过的县</span>
            <span class="opt-sub">{{ avoidVisited ? '已开启：盲盒不会抽到标记过「去过」的地方' : '已关闭：不避开，仍可抽到去过的地方' }}</span>
          </span>
          <span class="switch" :class="{ on: avoidVisited }"><span></span></span>
        </button>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.mask {
  position: fixed;
  inset: 0;
  z-index: 70;
  display: flex;
  align-items: flex-end;
  background: rgba(12, 16, 14, 0.5);
}
.panel {
  width: 100%;
  padding: 6px 18px calc(18px + env(safe-area-inset-bottom));
  background: var(--paper);
  border-radius: 14px 14px 0 0;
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
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 0 14px;
}
.head h3 {
  margin: 0 0 4px;
  font-family: var(--serif);
  font-size: 17px;
  font-weight: 500;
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
.opt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper-2);
  text-align: left;
  cursor: pointer;
}
.opt-text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.opt-name {
  font-size: 14px;
  color: var(--ink);
  letter-spacing: 0.02em;
}
.opt-sub {
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--muted);
}
.switch {
  flex: none;
  width: 40px;
  height: 24px;
  padding: 2px;
  border-radius: 12px;
  background: var(--line-strong);
  transition: background 0.15s;
}
.switch span {
  display: block;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--paper-2);
  transition: transform 0.15s;
}
.switch.on {
  background: var(--control);
}
.switch.on span {
  transform: translateX(16px);
}
.sheet-enter-active,
.sheet-leave-active {
  transition: opacity 0.16s ease;
}
.sheet-enter-from,
.sheet-leave-to {
  opacity: 0;
}
</style>
