<script setup lang="ts">
/**
 * 区县详情抽屉：列出该县各车站的直达车次。
 * 纯展示，收藏/去过状态与动作由父级注入。
 */

defineProps<{
  card: any
  favorite: boolean
  visited: boolean
}>()

const emit = defineEmits<{
  close: []
  'toggle-fav': []
  'toggle-visited': []
}>()

function fmtMinutes(m: number) {
  if (m < 60) return `${m} 分`
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}
</script>

<template>
  <div class="drawer-mask" @click.self="emit('close')">
    <div class="drawer">
      <div style="display: flex; justify-content: space-between; align-items: start">
        <div>
          <h3>{{ card.county }}</h3>
          <div class="where">
            {{ card.province }} · {{ card.city }} · 最快
            {{ fmtMinutes(card.minutes) }}
          </div>
          <div style="margin-top: 8px; display: flex; gap: 6px">
            <button class="mini-btn wide" :class="{ on: favorite }" @click="emit('toggle-fav')">
              {{ favorite ? '★ 已收藏' : '☆ 收藏' }}
            </button>
            <button class="mini-btn wide" :class="{ on: visited }" @click="emit('toggle-visited')">
              {{ visited ? '✓ 去过' : '◯ 标记去过' }}
            </button>
          </div>
        </div>
        <button class="ghost-btn" style="padding: 4px 9px; font-size: 12px" @click="emit('close')">
          关闭
        </button>
      </div>

      <div v-for="st in card.stations" :key="st.code" style="margin-bottom: 18px">
        <div style="display: flex; justify-content: space-between; align-items: baseline">
          <div style="font-family: var(--serif); font-size: 15px">
            {{ st.station }}站
            <span style="font-size: 11px; color: var(--muted); font-family: var(--sans)">
              距出发地 {{ st.distance }} km · {{ st.train_count }} 趟直达
            </span>
          </div>
          <div v-if="st.precision !== 'station'" style="font-size: 11px; color: var(--muted)">
            {{ st.precision === 'county' ? '站址在区县中心（近似）' : '按城市中心估算（近似）' }}
          </div>
        </div>

        <div class="train-row" v-for="t in st.trains" :key="t.code + t.dep">
          <div class="train-code">{{ t.code }}</div>
          <div class="train-times">
            <span v-if="t.from" style="color: var(--muted)">{{ t.from }}</span>
            {{ t.dep }} → {{ t.arr }}
            <span class="dur">{{ fmtMinutes(t.minutes) }}</span>
          </div>
          <div class="train-price">
            <div v-if="t.price">¥<b>{{ t.price }}</b></div>
            <div v-else style="color: var(--muted)">—</div>
          </div>
        </div>
      </div>

      <div style="font-size: 11px; color: var(--muted); line-height: 1.8; margin-top: 14px">
        仅列出售票中最快的若干趟直达车次，含 G/D/C。余票随时间变化，请以 12306 为准。
      </div>
    </div>
  </div>
</template>
