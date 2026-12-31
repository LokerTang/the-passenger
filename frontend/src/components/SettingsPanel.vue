<script setup lang="ts">
/**
 * 设置 / 关于面板。
 * 数据读写动作通过 emit 交给父级（父级持有 settings 与 API 调用），
 * 本组件只负责展示与本地交互态（确认态、忙碌态）。
 */
import { ref } from 'vue'
import type { AppSettings } from '../api'

const props = defineProps<{
  settings: AppSettings | null
  dataDir: string
  saving: boolean
  error: string
  needRestart: boolean
  version: string
  author: string
  email: string
  repo: string
  github: string
  clearing: boolean
  exporting: boolean
  /** 周末去哪儿：避开去过的县（前端 localStorage 偏好，不经过后端） */
  blindAvoid: boolean
}>()

const emit = defineEmits<{
  close: []
  'update:dataDir': [string]
  'update:autoUpdate': [boolean]
  'update:offline': [boolean]
  save: []
  restart: []
  'clear-cache': ['results' | 'all']
  'export-diagnostics': []
  'toggle-avoid': [boolean]
}>()

// 清空原始数据是不可逆的，要求点两次
const confirmAll = ref(false)

function askClearAll() {
  if (!confirmAll.value) {
    confirmAll.value = true
    return
  }
  confirmAll.value = false
  emit('clear-cache', 'all')
}
</script>

<template>
  <div class="overlay" @click.self="emit('close')">
    <div class="settings-panel">
      <div class="sp-head">
        <h2>设置</h2>
        <button class="gear" @click="emit('close')">✕</button>
      </div>

      <div class="sp-section">
        <div class="sp-title">数据存放位置</div>
        <div class="sp-desc">默认在系统 AppData 下。换位置会把现有数据库整体迁移过去，原路径不留下任何文件。</div>
        <input
          :value="dataDir"
          class="sp-input"
          placeholder="输入绝对路径，如 D://AppData//ThePassenger"
          @input="emit('update:dataDir', ($event.target as HTMLInputElement).value)"
        />
        <div class="sp-desc" style="color: var(--muted)">
          当前：{{ settings?.data_dir }}（{{ settings?.db_size_mb }} MB）
        </div>
      </div>

      <div class="sp-section" v-if="settings">
        <div class="sp-title">开关</div>
        <label class="sp-row">
          <span>接收更新提示</span>
          <input
            type="checkbox"
            :checked="settings.auto_update"
            @change="emit('update:autoUpdate', ($event.target as HTMLInputElement).checked)"
          />
        </label>
        <label class="sp-row">
          <span>离线模式（完全依赖本地快照，不联网）</span>
          <input
            type="checkbox"
            :checked="settings.offline"
            @change="emit('update:offline', ($event.target as HTMLInputElement).checked)"
          />
        </label>
        <label class="sp-row">
          <span>周末去哪儿：避开去过的县</span>
          <input
            type="checkbox"
            :checked="blindAvoid"
            @change="emit('toggle-avoid', ($event.target as HTMLInputElement).checked)"
          />
        </label>
      </div>

      <div class="sp-section" v-if="settings">
        <div class="sp-title">缓存</div>
        <div class="sp-desc" style="color: var(--muted)">
          时刻表 {{ settings.cache?.od_cache ?? 0 }} 条 · 查询结果 {{ settings.cache?.reach_cache ?? 0 }} 条
        </div>
        <div style="display: flex; gap: 8px; margin-top: 8px; flex-wrap: wrap">
          <button class="mini-btn wide" :disabled="clearing" @click="emit('clear-cache', 'results')">
            {{ clearing ? '清理中…' : '清空结果缓存' }}
          </button>
          <button class="mini-btn wide" :class="{ on: confirmAll }" :disabled="clearing" @click="askClearAll">
            {{ confirmAll ? '再点一次确认清空！' : '清空全部数据' }}
          </button>
        </div>
        <div class="sp-desc" style="color: var(--muted); margin-top: 6px">
          清空结果缓存只删聚合结果，时刻表还在；清空全部数据会连抓取的时刻表一起删（下次要重新联网搜集）。
        </div>
      </div>

      <div class="sp-section">
        <div class="sp-title">出问题时</div>
        <div class="sp-desc">导出一份诊断文件（版本、环境、库统计、日志尾部），发给作者便于定位。不含任何隐私内容。</div>
        <button class="mini-btn wide" :disabled="exporting" style="margin-top: 8px" @click="emit('export-diagnostics')">
          {{ exporting ? '导出中…' : '导出诊断文件' }}
        </button>
      </div>

      <div class="sp-section">
        <div class="sp-title">快捷键</div>
        <table class="sp-keys">
          <tr><td>/</td><td>聚焦出发地输入框</td></tr>
          <tr><td>Ctrl + Enter</td><td>立即开始查询</td></tr>
          <tr><td>1 – 5</td><td>把时长档位设为 1–5 小时</td></tr>
          <tr><td>B</td><td>打开「周末去哪儿」</td></tr>
          <tr><td>Esc</td><td>关闭面板 / 抽屉</td></tr>
        </table>
      </div>

      <div class="sp-section">
        <div class="sp-title">关于</div>
        <div class="sp-desc">
          高铁旅人 · The Passenger v{{ version }}<br />
          作者：{{ author }}<br />
          邮箱：{{ email }}<br />
          Gitee：<a :href="repo" target="_blank" rel="noopener" style="color: var(--teal)">{{ repo }}</a><br />
          GitHub：<a :href="github" target="_blank" rel="noopener" style="color: var(--teal)">{{ github }}</a>
        </div>
        <div class="sp-desc" style="margin-top: 8px">
          时刻表数据来自 12306 公开查询页面，仅供个人出行参考。本应用不提供任何购票、代购、抢票、候补能力。
        </div>
      </div>

      <div v-if="error" class="sp-error">{{ error }}</div>
      <div v-if="needRestart" class="sp-error" style="color: var(--teal)">
        数据已迁移到新位置，需要重启生效。
      </div>

      <div class="sp-foot">
        <button v-if="needRestart" class="update-btn" style="width: auto; padding: 8px 16px" @click="emit('restart')">
          重启
        </button>
        <button class="update-btn" style="width: auto; padding: 8px 16px" :disabled="saving" @click="emit('save')">
          {{ saving ? '保存中…' : '保存' }}
        </button>
      </div>
    </div>
  </div>
</template>
