<script setup lang="ts">
/**
 * 移动端城市选择器：手动输入 + 「省 → 市」列表。
 *
 * 只列**装在这份数据里**的城市。选到没覆盖的城市（东莞、拉萨）不再甩一句
 * 「换个别的地方」，而是明确说明未覆盖并给出可替代的出发地 —— 用户输入一个
 * 城市被直接拒绝，是最伤的一步。
 *
 * 搜索支持三种打法：中文（深圳）、全拼（shenzhen）、首字母（sz）。
 * 首字母由导出脚本预先生成：拼音是连写的，前端拿不到音节边界。
 */
import { computed, nextTick, ref, watch } from 'vue'

interface CityOpt {
  city: string
  province: string
  pinyin: string
  py_initials: string
  points: number
  hours: number[]
}

const props = defineProps<{
  open: boolean
  current: string
  cities: CityOpt[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'pick', city: string): void
}>()

const q = ref('')
const inputEl = ref<HTMLInputElement | null>(null)
const expandedProv = ref<Set<string>>(new Set())

const SPECIAL: Record<string, string> = {
  内蒙古自治区: '内蒙古',
  广西壮族自治区: '广西',
  宁夏回族自治区: '宁夏',
  新疆维吾尔自治区: '新疆',
  西藏自治区: '西藏',
  香港特别行政区: '香港',
  澳门特别行政区: '澳门',
}
function shortProv(p: string | undefined | null): string {
  if (!p) return '其他'
  if (SPECIAL[p]) return SPECIAL[p]
  return p.replace(/(省|市|特别行政区|自治区)$/, '')
}

function norm(s: string): string {
  return s
    .trim()
    .replace(/[\s·]/g, '')
    .replace(/(特别行政区|自治区|自治州|自治县|地区|新区|盟|市|县|区)$/u, '')
}

/** 打开时清空搜索，并展开当前城市所在省 */
watch(
  () => props.open,
  async (v) => {
    if (!v) return
    q.value = ''
    const cur = props.cities.find((c) => c.city === props.current)
    expandedProv.value = cur?.province ? new Set([cur.province]) : new Set()
    await nextTick()
    inputEl.value?.focus()
  },
)

interface ProvGroup {
  province: string
  cities: CityOpt[]
}

const groups = computed<ProvGroup[]>(() => {
  const m = new Map<string, CityOpt[]>()
  for (const c of props.cities) {
    const key = c.province || ''
    if (!m.has(key)) m.set(key, [])
    m.get(key)!.push(c)
  }
  return [...m.entries()]
    .map(([province, cities]) => ({ province, cities }))
    .sort((a, b) => shortProv(a.province).localeCompare(shortProv(b.province), 'zh'))
})

const key = computed(() => q.value.trim())
const searching = computed(() => key.value.length > 0)

function hit(c: CityOpt): boolean {
  const k = key.value
  if (!k) return true
  const lower = k.toLowerCase()
  const han = norm(k)
  if (han && norm(c.city).includes(han)) return true
  // 拼音只做前缀匹配：输入「an」不该把「长安」也翻出来
  if (/^[a-z]+$/.test(lower)) {
    return c.pinyin.startsWith(lower) || c.py_initials.startsWith(lower)
  }
  return false
}

const results = computed(() => (searching.value ? props.cities.filter(hit) : []))

/** 没覆盖时给点参考：同省有城市就给同省，再看同首字 */
const nearby = computed<CityOpt[]>(() => {
  if (!searching.value || results.value.length) return []
  const k = norm(key.value)
  if (!k) return []
  const head = k.slice(0, 1)
  const sameHead = props.cities.filter((c) => norm(c.city).startsWith(head))
  return sameHead.slice(0, 4)
})

function toggleProv(p: string): void {
  const next = new Set(expandedProv.value)
  if (next.has(p)) next.delete(p)
  else next.add(p)
  expandedProv.value = next
}

function submit(): void {
  if (results.value.length) emit('pick', results.value[0].city)
  else if (groups.value.length === 1 && groups.value[0].cities.length === 1) {
    emit('pick', groups.value[0].cities[0].city)
  }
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
            placeholder="城市名 / 拼音 / 首字母，如 深圳 sz"
            enterkeyhint="go"
            @keyup.enter="submit"
          />
          <button class="cancel" @click="emit('close')">取消</button>
        </div>

        <div class="list">
          <!-- 搜索态：平铺结果，不再按省分组 -->
          <template v-if="searching">
            <template v-if="results.length">
              <button
                v-for="c in results"
                :key="c.city"
                class="item"
                :class="{ on: c.city === current }"
                @click="emit('pick', c.city)"
              >
                <span class="nm">{{ c.city }}</span>
                <span class="meta">{{ shortProv(c.province) }} · {{ c.points }} 站</span>
              </button>
            </template>

            <div v-else class="empty">
              <p class="empty-title">暂时还没有「{{ key }}」的数据</p>
              <p class="empty-sub">离线数据覆盖 {{ cities.length }} 座城市，还没轮到它。</p>
              <template v-if="nearby.length">
                <p class="empty-sub">可以先从这些出发：</p>
                <div class="near">
                  <button v-for="c in nearby" :key="c.city" class="item small" @click="emit('pick', c.city)">
                    {{ c.city }}
                  </button>
                </div>
              </template>
            </div>
          </template>

          <!-- 浏览态：省 → 市 两级 -->
          <template v-else>
            <div v-for="g in groups" :key="g.province || '其他'" class="prov">
              <button class="prov-head" @click="toggleProv(g.province)">
                <span class="pname">{{ shortProv(g.province) }}</span>
                <span class="pmeta">{{ g.cities.length }} 城</span>
                <span class="chev" :class="{ open: expandedProv.has(g.province) }"></span>
              </button>
              <div v-if="expandedProv.has(g.province)" class="grid">
                <button
                  v-for="c in g.cities"
                  :key="c.city"
                  class="item"
                  :data-prov="g.province || '(空)'"
                  :class="{ on: c.city === current }"
                  @click="emit('pick', c.city)"
                >
                  <span class="nm">{{ c.city }}</span>
                  <span class="meta">{{ c.hours.length }} 档 · {{ c.points }} 站</span>
                </button>
              </div>
            </div>
          </template>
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
  padding: 6px 18px calc(12px + env(safe-area-inset-bottom));
  border-radius: 14px 14px 0 0;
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
  padding: 11px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--paper-2);
  color: var(--ink);
  font-size: 15px;
  outline: none;
}
.input:focus {
  border-color: var(--ink);
}
.cancel {
  flex: none;
  border: 0;
  background: transparent;
  color: var(--ink-2);
  font-size: 14px;
  padding: 10px 4px;
  cursor: pointer;
}
.list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-bottom: 8px;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(96px, 1fr));
  gap: 8px;
  padding: 4px 0 10px;
}
.item {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 11px 11px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--paper-2);
  text-align: left;
  cursor: pointer;
}
/* 选中用控件色描边：红色在这套界面里只表示"可达/车程"这类数据 */
.item.on {
  border-color: var(--control);
  background: var(--hover);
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
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.prov {
  border-bottom: 1px solid var(--line);
}
.prov:last-child {
  border-bottom: 0;
}
.prov-head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 13px 4px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.pname {
  font-family: var(--serif);
  font-size: 15px;
  color: var(--ink);
}
.pmeta {
  margin-left: auto;
  font-size: 12px;
  color: var(--muted);
}
.chev {
  width: 7px;
  height: 7px;
  border-right: 1.5px solid var(--muted);
  border-bottom: 1.5px solid var(--muted);
  transform: rotate(45deg);
  transition: transform 0.18s;
  margin-right: 3px;
}
.chev.open {
  transform: rotate(-135deg);
}
.empty {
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
