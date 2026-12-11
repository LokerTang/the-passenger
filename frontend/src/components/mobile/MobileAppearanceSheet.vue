<script setup lang="ts">
/**
 * 外观抽屉（仅移动端）。
 *
 * 三个选项就是三句人话：日常、深色、跟随系统。不做「自动/手动」两层设置，
 * 也不做调色板自定义 —— 这套界面的配色是设计出来的，让用户调只会越调越乱。
 *
 * 桌面端没有这个入口：桌面锁在日常配色（App.vue 里不调用 setThemeMode）。
 */
import type { ThemeMode } from '../../theme'

defineProps<{
  open: boolean
  mode: ThemeMode
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'pick', mode: ThemeMode): void
}>()

const OPTIONS: { key: ThemeMode; label: string; sub: string }[] = [
  { key: 'light', label: '日常', sub: '纸面配色，白天与室内' },
  { key: 'dark', label: '深色', sub: '夜里看更省眼' },
  { key: 'auto', label: '跟随系统', sub: '按手机的显示设置自动切换' },
]
</script>

<template>
  <Transition name="sheet">
    <div v-if="open" class="mask" @click.self="emit('close')">
      <div class="panel">
        <div class="bar"><span></span></div>

        <div class="head">
          <div>
            <h3>外观</h3>
            <p class="sub">只换配色。离线数据、查询结果都不受影响。</p>
          </div>
          <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
        </div>

        <div class="opts">
          <button
            v-for="o in OPTIONS"
            :key="o.key"
            class="opt"
            :class="{ on: mode === o.key }"
            @click="emit('pick', o.key)"
          >
            <span class="opt-text">
              <span class="opt-name">{{ o.label }}</span>
              <span class="opt-sub">{{ o.sub }}</span>
            </span>
            <span class="radio" :class="{ on: mode === o.key }"></span>
          </button>
        </div>

        <p class="foot">桌面版固定为日常配色，没有这一项。</p>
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
.opts {
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--paper-2);
  overflow: hidden;
}
.opt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  padding: 13px 14px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.opt + .opt {
  border-top: 1px solid var(--line);
}
.opt:active {
  background: var(--hover);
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
  color: var(--muted);
}
/* 选中用控件色的一圈实心点，不用对勾：对勾是"确认"，这里是"当前项" */
.radio {
  flex: none;
  width: 17px;
  height: 17px;
  border: 1px solid var(--line-strong);
  border-radius: 50%;
  transition: border-color 0.15s, border-width 0.15s;
}
.radio.on {
  border: 5px solid var(--control);
}
.foot {
  margin: 12px 0 0;
  font-size: 11px;
  text-align: center;
  color: var(--muted);
}
</style>
