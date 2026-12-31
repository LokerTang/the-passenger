<script setup lang="ts">
/**
 * 移动端「设置」抽屉：偏好（周末去哪儿避开去过的县）+ 关于。
 * 桌面端对应 SettingsPanel；关于信息统一来自 src/about.ts。
 */
import { APP_AUTHOR, APP_EMAIL, APP_GITEE, APP_GITHUB } from '../../about'

defineProps<{
  open: boolean
  avoidVisited: boolean
  version: string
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
            <h3>设置</h3>
            <p class="sub">偏好与关于</p>
          </div>
          <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
        </div>

        <div class="sec">
          <div class="sec-title">偏好</div>
          <button class="opt" role="switch" :aria-checked="avoidVisited" @click="emit('toggle-avoid')">
            <span class="opt-text">
              <span class="opt-name">避开去过的县</span>
              <span class="opt-sub">{{ avoidVisited ? '已开启：盲盒不会抽到标记过「去过」的地方' : '已关闭：不避开，仍可抽到去过的地方' }}</span>
            </span>
            <span class="switch" :class="{ on: avoidVisited }"><span></span></span>
          </button>
        </div>

        <div class="sec">
          <div class="sec-title">关于</div>
          <div class="about">
            <div class="about-name">
              高铁旅人 · The Passenger <span class="ver">v{{ version }}</span>
            </div>
            <div class="about-row"><span class="k">作者</span><span class="v">{{ APP_AUTHOR }}</span></div>
            <div class="about-row"><span class="k">邮箱</span><a class="v link" :href="`mailto:${APP_EMAIL}`">{{ APP_EMAIL }}</a></div>
            <div class="about-row"><span class="k">Gitee</span><a class="v link" :href="APP_GITEE" target="_blank" rel="noopener">{{ APP_GITEE }}</a></div>
            <div class="about-row"><span class="k">GitHub</span><a class="v link" :href="APP_GITHUB" target="_blank" rel="noopener">{{ APP_GITHUB }}</a></div>
            <p class="note">
              时刻表数据来自 12306 公开查询页面，仅供个人出行参考。本应用不提供任何购票、代购、抢票、候补能力。
            </p>
          </div>
        </div>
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
  max-height: 86vh;
  overflow-y: auto;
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
  padding: 6px 0 12px;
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
.sec + .sec {
  margin-top: 16px;
}
.sec-title {
  margin-bottom: 8px;
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--muted);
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
.about {
  padding: 13px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper-2);
}
.about-name {
  margin-bottom: 10px;
  font-family: var(--serif);
  font-size: 14.5px;
  color: var(--ink);
  letter-spacing: 0.02em;
}
.about-name .ver {
  margin-left: 4px;
  font-family: inherit;
  font-size: 11.5px;
  color: var(--muted);
}
.about-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 4px 0;
  font-size: 12.5px;
  line-height: 1.5;
}
.about-row .k {
  flex: none;
  width: 3.6em;
  color: var(--muted);
  font-size: 11.5px;
}
.about-row .v {
  min-width: 0;
  color: var(--ink-2);
  word-break: break-all;
}
.about-row .link {
  color: var(--teal);
  text-decoration: none;
}
.note {
  margin: 10px 0 0;
  padding-top: 9px;
  border-top: 1px solid var(--line);
  font-size: 11px;
  line-height: 1.7;
  color: var(--muted);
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
