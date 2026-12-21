<script setup lang="ts">
/**
 * 结果列表：标题与排序、首次引导、空状态、省分组卡片、底部合规说明。
 *
 * 纯展示组件——排序/筛选/收藏等状态与动作都由父级持有，通过 props 与 emit 往来。
 */

import { ref, watch } from 'vue'
import type { WeatherPoint } from '../weather'
import { cardWeatherKey, isGoodWeather, weatherLabel, weatherOn } from '../weatherIndex'

const props = defineProps<{
  hasResult: boolean
  busy: boolean
  /** 查询进行中、结果尚未落定时的渐进列表 */
  live?: boolean
  visibleCards: any[]
  flatCards: any[]
  groupedCards: Array<{ province: string; cards: any[]; fastest: number; minPrice: number | null }>
  sortBy: 'time' | 'price' | 'trains'
  hideVisited: boolean
  activePlace: string | null
  isFav: (c: any) => boolean
  isVisited: (c: any) => boolean
  /** 目的地当天天气（按省|市|县取）；不传则不显示天气与晴好排序 */
  weatherByPlace?: Map<string, WeatherPoint>
  /** 查询日期 YYYY-MM-DD；为空表示当天/实时 */
  weatherDate?: string
  weatherFirst?: boolean
}>()

const emit = defineEmits<{
  'update:sortBy': ['time' | 'price' | 'trains']
  'toggle-hide-visited': []
  'toggle-weather-first': []
  'show-all': []
  'open-card': [place: string]
  'toggle-fav': [card: any]
  'toggle-visited': [card: any]
  'export-share': []
}>()

/** 卡片对应区县在目标日期的天气（没有天气数据时返回 null，卡片不留空行） */
function wxView(c: any) {
  const w = props.weatherByPlace?.get(cardWeatherKey(c))
  return weatherOn(w, props.weatherDate || '')
}
function wxText(c: any): string {
  return weatherLabel(wxView(c))
}
function wxGood(c: any): boolean {
  return isGoodWeather(wxView(c))
}

function fmtMinutes(m: number) {
  if (m < 60) return `${m} 分`
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}

const sortLabel = { time: '车程', price: '票价', trains: '车次' } as const

/**
 * 省份展开状态：默认全部收起，点省名才展开下面的县市。
 * 结果集换了（换城市/时长）就重置，避免残留到新结果上。
 */
const expanded = ref<Set<string>>(new Set())
watch(
  () => props.groupedCards.map((g) => g.province).join('|'),
  () => {
    expanded.value = new Set()
  },
)
function toggleProvince(prov: string) {
  const next = new Set(expanded.value)
  if (next.has(prov)) next.delete(prov)
  else next.add(prov)
  expanded.value = next
}
</script>

<template>
  <div class="results">
    <!-- 没有结果时不占标题栏，把空间让给引导语 -->
    <div v-if="hasResult" class="results-head">
      <div class="results-title">
        可以去的县市
        <span class="count" v-if="hasResult">
          <template v-if="live">正在查询… 已发现 {{ visibleCards.length }} 处，列表会随结果自动补全</template>
          <template v-else>
            共 {{ visibleCards.length }} 处
            <template v-if="hideVisited && visibleCards.length !== flatCards.length">
              （已隐藏 {{ flatCards.length - visibleCards.length }} 处去过的）
            </template>
            · 按{{ sortLabel[sortBy] }}排列
          </template>
        </span>
      </div>
      <div class="sort-tabs" v-if="hasResult && !live">
        <button :class="{ on: sortBy === 'time' }" @click="emit('update:sortBy', 'time')">车程</button>
        <button :class="{ on: sortBy === 'price' }" @click="emit('update:sortBy', 'price')">票价</button>
        <button :class="{ on: sortBy === 'trains' }" @click="emit('update:sortBy', 'trains')">车次</button>
        <button
          :class="{ on: hideVisited }"
          :title="hideVisited ? '显示全部' : '隐藏我标记过「去过」的地方'"
          @click="emit('toggle-hide-visited')"
        >
          隐藏去过
        </button>
        <button
          v-if="(weatherByPlace && weatherByPlace.size > 0) || weatherFirst"
          class="weather-first"
          :class="{ on: weatherFirst }"
          :title="weatherFirst ? '恢复原排序' : '把当天天气晴好的目的地排在前面（不隐藏任何地方）'"
          @click="emit('toggle-weather-first')"
        >
          晴好优先
        </button>
        <button class="share-btn" @click="emit('export-share')">分享图</button>
      </div>
    </div>

    <div v-if="!hasResult && !busy" class="empty-state onboard">
      <div class="big">周末只有两天，但县城有很多个</div>
      <div>它不卖票，只回答一个问题：这个周末，我能去哪些没去过的地方。</div>

      <div class="steps">
        <div class="step">
          <span class="num">1</span>
          <div>
            <b>选出发地</b>
            <div>输入你所在的城市，或点下面的快捷城市</div>
          </div>
        </div>
        <div class="step">
          <span class="num">2</span>
          <div>
            <b>拖到能接受的车程</b>
            <div>按「最短直达历时」算，不是公里数</div>
          </div>
        </div>
        <div class="step">
          <span class="num">3</span>
          <div>
            <b>点开卡片看车次</b>
            <div>顺手 ☆ 收藏、✓ 标记去过，下次就知道该去哪儿了</div>
          </div>
        </div>
      </div>

      <div style="margin-top: 8px; font-size: 11.5px">
        试试 <span class="kbd">深圳</span> + <span class="kbd">3 小时</span>
      </div>
    </div>

    <div v-if="hasResult && !visibleCards.length && flatCards.length" class="empty-state">
      <div class="big">这个范围内的地方你都去过了</div>
      <div>关闭「隐藏去过」，或者换一个更长的车程。</div>
      <div style="margin-top: 10px">
        <button class="ghost-btn" @click="emit('show-all')">显示全部 {{ flatCards.length }} 处</button>
      </div>
    </div>

    <div v-if="hasResult && !flatCards.length" class="empty-state">
      <div class="big">这个时长内没有直达车</div>
      <div>把滑块往右拉一点，或者换一个出发城市。</div>
    </div>

    <div v-for="g in groupedCards" :key="g.province" class="province-block">
      <button class="province-head" :class="{ open: expanded.has(g.province) }" @click="toggleProvince(g.province)">
        <span class="province-name">{{ g.province }}</span>
        <!-- 收起状态也给一点实底：最快多久、最低多少钱，扫一眼就知道值不值得点开 -->
        <span class="province-meta">
          {{ g.cards.length }} 处 · 最快 {{ fmtMinutes(g.fastest || 0) }}
          <template v-if="g.minPrice !== null"> · ¥{{ g.minPrice }} 起</template>
        </span>
        <span class="chev" :class="{ open: expanded.has(g.province) }"></span>
      </button>
      <div v-if="expanded.has(g.province)" class="cards">
        <div
          v-for="c in g.cards"
          :key="c.county"
          class="card"
          :class="{ active: activePlace === c.county, visited: isVisited(c) }"
          @click="emit('open-card', c.county)"
        >
          <div class="place">
            {{ c.county }}
            <span v-if="c.discount" class="badge">{{ (c.discount * 10).toFixed(1) }} 折</span>
            <span class="card-actions">
              <button
                class="mini-btn"
                :class="{ on: isFav(c) }"
                :title="isFav(c) ? '取消收藏' : '收藏'"
                @click.stop="emit('toggle-fav', c)"
              >
                {{ isFav(c) ? '★' : '☆' }}
              </button>
              <button
                class="mini-btn"
                :class="{ on: isVisited(c) }"
                :title="isVisited(c) ? '取消去过标记' : '标记去过'"
                @click.stop="emit('toggle-visited', c)"
              >
                {{ isVisited(c) ? '✓' : '◯' }}
              </button>
            </span>
          </div>
          <div class="sub">
            {{ c.county === c.city ? c.province : c.city }} · {{ c.stationCount }} 站
            <span v-if="c.firstDep" class="dep-range">首班 {{ c.firstDep }} · 末班 {{ c.lastDep }}</span>
          </div>
          <div v-if="wxText(c)" class="card-wx" :class="{ good: wxGood(c) }">{{ wxText(c) }}</div>
          <div class="metrics">
            <div class="time">{{ fmtMinutes(c.minutes) }}</div>
            <div class="price" v-if="c.price">¥<b>{{ c.price }}</b> 起</div>
          </div>
          <div class="tag-row">
            <span v-for="s in c.stations.slice(0, 3)" :key="s.code" class="mini-tag">
              {{ s.station }} · {{ s.train_count }} 趟
            </span>
          </div>
        </div>
      </div>
    </div>

    <slot name="transfers" />

    <div v-if="hasResult && flatCards.length" style="margin: 26px 0 8px; font-size: 11px; color: var(--muted); line-height: 1.9">
      数据来自 12306 公开查询，仅供出行参考，实时余票与票价请以 12306 官方为准。<br />
      本站不提供任何购票、代购能力。
    </div>
  </div>
</template>

<style scoped>
.card-wx {
  margin-top: 4px;
  font-size: 11px;
  color: var(--muted);
  letter-spacing: 0.01em;
}
.card-wx.good {
  color: var(--teal);
}
</style>
