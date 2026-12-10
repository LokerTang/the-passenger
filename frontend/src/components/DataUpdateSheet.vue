<script setup lang="ts">
/**
 * 数据更新抽屉（仅移动端）。
 *
 * 定位：让「换个日期的新数据」不必重装 APK。这里不联网查询、不抓 12306，
 * 只是把桌面端已经算好的离线包取回来替换本地那一份。
 */
import type { DataManifest, LocalDataInfo } from './dataUpdate'

const props = defineProps<{
  open: boolean
  current: LocalDataInfo | null
  remote: DataManifest | null
  hasUpdate: boolean
  checking: boolean
  applying: boolean
  progressText: string
  error: string
  notice: string
}>()

defineEmits<{
  (e: 'close'): void
  (e: 'check'): void
  (e: 'apply'): void
  (e: 'reset'): void
}>()

function fmtSize(bytes: number): string {
  if (!bytes) return ''
  if (bytes < 1048576) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

function busyText(): string {
  if (props.checking) return '正在检查…'
  if (props.applying) return props.progressText || '正在更新…'
  return ''
}
</script>

<template>
  <Transition name="sheet">
    <div v-if="open" class="mask" @click.self="$emit('close')">
      <div class="panel">
        <div class="bar"><span></span></div>

        <div class="head">
          <div>
            <h3>离线数据</h3>
            <p class="sub">应用不会联网查询车次，这里只更换内置的离线数据包。</p>
          </div>
          <button class="x" aria-label="关闭" @click="$emit('close')">✕</button>
        </div>

        <div class="card">
          <div class="row">
            <span class="k">当前使用</span>
            <span class="v">{{ current?.generated_at || '读取中…' }}</span>
          </div>
          <div class="row">
            <span class="k">覆盖范围</span>
            <span class="v">
              <template v-if="current">{{ current.city_count }} 城 · {{ current.points }} 站</template>
              <template v-else>—</template>
            </span>
          </div>
          <div class="row">
            <span class="k">来源</span>
            <span class="v">
              <span class="tag" :class="current?.source === 'remote' ? 'tag-new' : 'tag-builtin'">
                {{ current?.source === 'remote' ? '已更新' : '应用内置' }}
              </span>
            </span>
          </div>
        </div>

        <div v-if="hasUpdate && remote" class="card card-new">
          <div class="new-title">发现新数据</div>
          <div class="row">
            <span class="k">发布日期</span>
            <span class="v">{{ remote.generated_at }}</span>
          </div>
          <div class="row">
            <span class="k">覆盖范围</span>
            <span class="v">{{ remote.city_count }} 城 · {{ remote.points }} 站</span>
          </div>
          <div class="row">
            <span class="k">下载大小</span>
            <span class="v">{{ fmtSize(remote.size) }}</span>
          </div>
          <p v-if="remote.notes" class="notes">{{ remote.notes }}</p>
        </div>

        <p v-if="error" class="msg msg-err">{{ error }}</p>
        <p v-else-if="notice" class="msg msg-ok">{{ notice }}</p>
        <p v-else-if="busyText()" class="msg">{{ busyText() }}</p>

        <button v-if="hasUpdate" class="btn primary" :disabled="applying || checking" @click="$emit('apply')">
          {{ applying ? busyText() || '正在更新…' : '下载并更新' }}
        </button>
        <button v-else class="btn primary" :disabled="checking || applying" @click="$emit('check')">
          {{ checking ? '正在检查…' : '检查更新' }}
        </button>

        <button
          v-if="current?.source === 'remote'"
          class="btn ghost"
          :disabled="applying || checking"
          @click="$emit('reset')"
        >
          恢复应用内置数据
        </button>

        <p class="foot">数据由桌面端离线计算后发布，仅供出行参考。</p>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  background: rgba(30, 26, 20, 0.42);
  display: flex;
  align-items: flex-end;
}
.panel {
  width: 100%;
  max-height: 86vh;
  overflow-y: auto;
  background: var(--paper, #fbf8f3);
  border-radius: 14px 14px 0 0;
  padding: 6px 18px calc(18px + env(safe-area-inset-bottom));
  box-shadow: 0 -8px 30px rgba(0, 0, 0, 0.16);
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
  background: var(--line-strong, #d8d1c6);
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
  font-size: 17px;
  color: var(--ink, #2c2823);
}
.sub {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--ink-2, #6f675d);
}
.x {
  border: 0;
  background: transparent;
  font-size: 15px;
  color: var(--muted, #6f675d);
  padding: 4px 6px;
  cursor: pointer;
}
.card {
  border: 1px solid var(--line, #e6e0d6);
  border-radius: var(--radius, 10px);
  background: var(--paper-2, #f4efe6);
  padding: 10px 12px;
  margin-bottom: 10px;
}
.card-new {
  border-color: var(--teal, #2f7d73);
  background: color-mix(in srgb, var(--teal, #2f7d73) 7%, var(--paper-2, #f4efe6));
}
.new-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--teal, #2f7d73);
  margin-bottom: 6px;
}
.row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  line-height: 1.9;
}
.k {
  color: var(--ink-2, #6f675d);
  flex: none;
}
.v {
  color: var(--ink, #2c2823);
  text-align: right;
}
.tag {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 4px;
  font-size: 11px;
  line-height: 1.6;
}
.tag-builtin {
  background: rgba(0, 0, 0, 0.06);
  color: var(--ink-2, #6f675d);
}
.tag-new {
  background: var(--ink, #151c19);
  color: var(--bar-ink, #f4f1e8);
}
.notes {
  margin: 8px 0 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ink-2, #6f675d);
}
.msg {
  margin: 2px 0 10px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ink-2, #6f675d);
}
.msg-err {
  color: #b4462f;
}
.msg-ok {
  color: var(--teal, #2f7d73);
}
.btn {
  width: 100%;
  border-radius: var(--radius-sm, 6px);
  padding: 12px;
  font-size: 14px;
  cursor: pointer;
  border: 1px solid transparent;
}
.btn:disabled {
  opacity: 0.6;
  cursor: default;
}
.primary {
  background: var(--ink, #151c19);
  color: var(--bar-ink, #f4f1e8);
}
.ghost {
  margin-top: 8px;
  background: transparent;
  border-color: var(--line-strong, #d8d1c6);
  color: var(--ink-2, #6f675d);
}
.foot {
  margin: 12px 0 0;
  font-size: 11px;
  text-align: center;
  color: var(--muted, #6f675d);
}

.sheet-enter-active,
.sheet-leave-active {
  transition: opacity 0.22s ease;
}
.sheet-enter-active .panel,
.sheet-leave-active .panel {
  transition: transform 0.26s cubic-bezier(0.32, 0.72, 0, 1);
}
.sheet-enter-from,
.sheet-leave-to {
  opacity: 0;
}
.sheet-enter-from .panel,
.sheet-leave-to .panel {
  transform: translateY(100%);
}
</style>
