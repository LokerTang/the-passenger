<script setup lang="ts">
/**
 * 应用更新抽屉（仅 Android 原生壳）。
 *
 * 下载与校验由原生插件完成，装包由系统安装器确认；这里只展示版本信息、
 * 进度与权限引导，不替用户静默安装。
 */
import type { AppUpdateState } from '../appUpdate'
import type { AppUpdateStatus } from '../composables/useAppUpdate'

const props = defineProps<{
  open: boolean
  currentVersion: string
  info: AppUpdateState | null
  hasUpdate: boolean
  checking: boolean
  downloading: boolean
  progress: number
  loaded: number
  total: number
  status: AppUpdateStatus
  error: string
  notice: string
  permissionAllowed: boolean
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'check'): void
  (e: 'apply'): void
}>()

function fmtSize(bytes: number): string {
  if (!bytes) return '—'
  if (bytes < 1048576) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / 1048576).toFixed(1)} MB`
}

function pct(): number {
  return Math.max(0, Math.min(100, Math.round(props.progress * 100)))
}

function primaryLabel(): string {
  if (props.checking) return '正在检查…'
  if (props.downloading) return `正在下载 ${pct()}%`
  if (props.status === 'installing') return '请在系统安装器中完成安装'
  if (props.status === 'need-permission') return '继续更新'
  if (props.status === 'failed') return '重试更新'
  return props.hasUpdate ? '下载并更新' : '检查更新'
}

function primaryDisabled(): boolean {
  return props.checking || props.downloading || props.status === 'installing'
}

function primaryAction(): void {
  if (props.hasUpdate || props.status === 'failed' || props.status === 'need-permission') {
    emit('apply')
  } else {
    emit('check')
  }
}
</script>

<template>
  <Transition name="sheet">
    <div v-if="open" class="mask" @click.self="emit('close')">
      <div class="panel">
        <div class="bar"><span></span></div>

        <div class="head">
          <div>
            <h3>应用更新</h3>
            <p class="sub">版本更新会下载新的安装包；离线数据仍在应用内单独更新。</p>
          </div>
          <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
        </div>

        <div class="card">
          <div class="row">
            <span class="k">当前版本</span>
            <span class="v">v{{ currentVersion }}</span>
          </div>
          <div class="row">
            <span class="k">最新版本</span>
            <span class="v">{{ info?.latest ? `v${info.latest}` : '—' }}</span>
          </div>
          <div v-if="info?.apk" class="row">
            <span class="k">安装包大小</span>
            <span class="v">{{ fmtSize(info.apk.size || 0) }}</span>
          </div>
        </div>

        <div v-if="hasUpdate && info?.apk" class="card card-new">
          <div class="new-title">发现新版本 v{{ info.latest }}</div>
          <p class="notes">下载完成后会打开系统安装器，点「安装」即可覆盖升级，本地离线数据与设置会保留。</p>
          <ul v-if="info.notes?.length" class="notes-list">
            <li v-for="(n, i) in info.notes" :key="i">{{ n }}</li>
          </ul>
        </div>

        <template v-if="status === 'downloading' || downloading">
          <div class="progress-track" style="margin: 10px 0 6px">
            <div class="progress-fill" :style="{ width: pct() + '%' }"></div>
          </div>
          <p class="progress-text">
            正在下载 {{ pct() }}%
            <template v-if="info?.apk?.size"> · {{ fmtSize(loaded || 0) }} / {{ fmtSize(info.apk.size) }}</template>
          </p>
        </template>

        <p v-if="error" class="msg msg-err">{{ error }}</p>
        <p v-else-if="notice" class="msg msg-ok">{{ notice }}</p>
        <p v-else-if="!permissionAllowed && status !== 'installing'" class="msg">
          首次安装需要允许本应用「安装未知应用」，点下方按钮会打开系统设置。
        </p>
        <p v-else-if="status === 'installing'" class="msg msg-ok">
          已打开系统安装器，如未看到请回到桌面查收通知。
        </p>

        <button
          class="btn primary"
          :disabled="primaryDisabled()"
          @click="primaryAction"
        >
          {{ primaryLabel() }}
        </button>

        <p class="foot">系统会弹出安装确认，这是 Android 的安全限制；更新不会清除本地数据。</p>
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
  color: var(--muted, #7a7266);
}
.x {
  border: 0;
  background: transparent;
  color: var(--muted, #7a7266);
  font-size: 16px;
  padding: 2px 4px;
  cursor: pointer;
}
.card {
  border: 1px solid var(--line, #e4ded3);
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 10px;
  background: var(--paper-2, #f5f1e9);
}
.card-new {
  border-color: var(--accent, #b4472d);
}
.new-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink, #2c2823);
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
.notes {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ink-2, #6f675d);
}
.notes-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--ink-2, #6f675d);
}
.progress-track {
  height: 6px;
  border-radius: 3px;
  background: var(--line, #e4ded3);
  overflow: hidden;
}
.progress-fill {
  height: 100%;
  background: var(--control, #2f4a3e);
  transition: width 0.15s linear;
}
.progress-text {
  margin: 0 0 8px;
  font-size: 12px;
  color: var(--ink-2, #6f675d);
}
.msg {
  margin: 2px 0 10px;
  font-size: 12px;
  line-height: 1.6;
  color: var(--ink-2, #6f675d);
}
.msg-err {
  color: var(--accent, #b4472d);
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
.foot {
  margin: 12px 0 0;
  font-size: 11px;
  line-height: 1.5;
  text-align: center;
  color: var(--muted, #6f675d);
}
</style>
