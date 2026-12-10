<script setup lang="ts">
/**
 * 移动端城市选择器：手动输入 + 已覆盖城市列表。
 *
 * 只列**装在这份数据里**的城市。选到没覆盖的城市（东莞、拉萨）不再甩一句
 * 「换个别的地方」，而是明确说明未覆盖，并给出最近可用的替代 —— 用户输入
 * 一个城市被直接拒绝，是最伤的一步。
 */
import { computed, nextTick, ref, watch } from 'vue'

const props = defineProps<{
  open: boolean
  current: string
  cities: { city: string; points: number; hours: number[] }[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'pick', city: string): void
}>()

const q = ref('')
const inputEl = ref<HTMLInputElement | null>(null)

watch(
  () => props.open,
  async (v) => {
    if (!v) return
    q.value = ''
    await nextTick()
    inputEl.value?.focus()
  },
)

/** 去掉行政区划后缀再比，让「深圳市」「深圳地区」都能命中 */
function norm(s: string): string {
  return s
    .trim()
    .replace(/[\s·]/g, '')
    .replace(/(特别行政区|自治区|自治州|自治县|地区|新区|盟|市|县|区)$/u, '')
}

const filtered = computed(() => {
  const key = norm(q.value)
  if (!key) return props.cities
  return props.cities.filter((c) => norm(c.city).includes(key))
})

/** 城市名里第一个字相同就当作「就近参考」，只是提示，不做地理计算 */
const nearby = computed(() => {
  const key = norm(q.value)
  if (!key || filtered.value.length) return []
  const head = key.slice(0, 1)
  return props.cities.filter((c) => norm(c.city).startsWith(head)).slice(0, 4)
})

function submit(): void {
  const first = filtered.value[0]
  if (first) emit('pick', first.city)
}
</script>

<template>
  <Transition name="sheet">
    <div v-if="open" class="mask" @click.self="emit('close')">
      <div class="panel">
        <div class="bar"><span></span></div>

        <div class="search">
          <input
            ref="inputEl"
            v-model="q"
            class="input"
            type="search"
            placeholder="输入城市名，如 深圳"
            enterkeyhint="go"
            @keyup.enter="submit"
          />
          <button class="cancel" @click="emit('close')">取消</button>
        </div>

        <div class="list">
          <template v-if="filtered.length">
            <button
              v-for="c in filtered"
              :key="c.city"
              class="item"
              :class="{ on: c.city === current }"
              @click="emit('pick', c.city)"
            >
              <span class="nm">{{ c.city }}</span>
              <span class="meta">{{ c.hours.length }} 档 · {{ c.points }} 站</span>
            </button>
          </template>

          <div v-else class="empty">
            <p class="empty-title">暂时还没有「{{ q.trim() }}」的数据</p>
            <p class="empty-sub">
              现在的离线数据覆盖 {{ cities.length }} 座城市，还没轮到它。
            </p>
            <template v-if="nearby.length">
              <p class="empty-sub">可以先从这些出发：</p>
              <div class="near">
                <button v-for="c in nearby" :key="c.city" class="item small" @click="emit('pick', c.city)">
                  {{ c.city }}
                </button>
              </div>
            </template>
          </div>
        </div>

        <p class="foot">数据来自 12306 公开查询，仅供出行参考</p>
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
  background: rgba(30, 26, 20, 0.42);
}
.panel {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-height: 88vh;
  padding: 6px 16px calc(12px + env(safe-area-inset-bottom));
  border-radius: 18px 18px 0 0;
  background: var(--paper);
}
.bar {
  display: flex;
  justify-content: center;
  padding: 6px 0 4px;
}
.bar span {
  width: 38px;
  height: 4px;
  border-radius: 2px;
  background: var(--line-strong);
}
.search {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 0 12px;
}
.input {
  flex: 1;
  min-width: 0;
  padding: 11px 13px;
  border: 1px solid var(--line-strong);
  border-radius: 11px;
  background: var(--paper-2);
  color: var(--ink);
  font-size: 15px;
  outline: none;
}
.input:focus {
  border-color: var(--teal);
}
.cancel {
  flex: none;
  border: 0;
  background: transparent;
  color: var(--teal);
  font-size: 14px;
  padding: 10px 4px;
  cursor: pointer;
}
.list {
  flex: 1;
  overflow-y: auto;
  overscroll-behavior: contain;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
  gap: 8px;
  align-content: start;
  padding-bottom: 8px;
}
.item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 11px 10px;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: var(--paper-2);
  text-align: left;
  cursor: pointer;
}
.item.on {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.item.small {
  padding: 7px 12px;
  font-size: 13px;
}
.nm {
  font-size: 15px;
  color: var(--ink);
}
.meta {
  font-size: 11px;
  color: var(--muted);
}
.empty {
  grid-column: 1 / -1;
  padding: 26px 4px;
}
.empty-title {
  margin: 0 0 6px;
  font-size: 14px;
  color: var(--ink);
}
.empty-sub {
  margin: 0 0 8px;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--muted);
}
.near {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.foot {
  margin: 6px 0 0;
  padding-top: 8px;
  border-top: 1px solid var(--line);
  font-size: 11px;
  text-align: center;
  color: var(--muted);
}

.sheet-enter-active,
.sheet-leave-active {
  transition: opacity 0.22s ease;
}
.sheet-enter-active .panel,
.sheet-leave-active .panel {
  transition: transform 0.28s cubic-bezier(0.32, 0.72, 0, 1);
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
