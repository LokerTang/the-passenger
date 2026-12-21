<script setup lang="ts">
/**
 * 一次中转候选（估算）：直达到不了的城市，经已缓存枢纽换乘的可行方案。
 *
 * 口径来自后端 `transfer.py`：两段均为高速字头（X/G/T/K/D/C）、同站换乘留 20 分钟/异站 60 分钟、
 * 总时长 <= 当前档位；仅在目的地该档没有直达时出现。数据只来自已缓存线路，
 * 不额外发请求，也不保证能买到衔接车票 —— 文案必须一直说清「估算」。
 */
defineProps<{
  transfers: any[]
  origin: string
  compact?: boolean
}>()

function fmtMinutes(m: number): string {
  if (!Number.isFinite(m)) return '—'
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}
function money(v: any): string {
  return typeof v === 'number' && v > 0 ? `¥${Math.round(v)}` : '—'
}
</script>

<template>
  <section class="transfers" :class="{ compact }" data-transfers>
    <div class="tr-head">
      <span class="tr-title">一次中转可达（估算）</span>
      <span class="tr-sub">直达缺失的城市 · 基于已缓存线路，换乘时间需自行留足，以 12306 为准</span>
    </div>
    <div v-for="t in transfers" :key="t.station + t.hub" class="tr-card">
      <div class="tr-top">
        <span class="tr-place">
          {{ t.county }}
          <small>{{ t.province }} · {{ t.city }}</small>
        </span>
        <span class="tr-total">{{ fmtMinutes(t.minutes) }} <i>约 {{ money(t.price) }}</i></span>
      </div>
      <div class="tr-route">
        <template v-for="(leg, i) in t.legs || []" :key="i">
          <span v-if="i > 0" class="tr-wait">经 {{ t.hub_station || t.hub }} 等 {{ t.wait }} 分</span>
          <span class="tr-leg">
            <b>{{ leg.code }}</b>
            {{ leg.from }} {{ leg.dep }} → {{ leg.to }} {{ leg.arr }}
          </span>
        </template>
      </div>
    </div>
    <p class="tr-note">估算：两段车次分别来自缓存时刻表，未校验接续购票、站台与当日余票。</p>
  </section>
</template>

<style scoped>
.transfers {
  margin: 6px 0 20px;
  padding: 14px 16px;
  border: 1px dashed var(--line-strong);
  border-radius: 12px;
  background: var(--paper-2);
}
.transfers.compact {
  margin: 0 16px 18px;
  padding: 12px 12px;
}
.tr-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-bottom: 10px;
}
.tr-title {
  font-family: var(--serif);
  font-size: 14px;
  color: var(--ink);
  letter-spacing: 0.03em;
}
.tr-sub {
  font-size: 11px;
  color: var(--muted);
  line-height: 1.5;
}
.tr-card {
  padding: 9px 0;
  border-top: 1px solid var(--line);
}
.tr-card:first-of-type {
  border-top: 0;
}
.tr-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}
.tr-place {
  font-size: 14px;
  font-weight: 500;
  color: var(--ink);
}
.tr-place small {
  margin-left: 6px;
  font-size: 11px;
  font-weight: 400;
  color: var(--muted);
}
.tr-total {
  font-size: 12.5px;
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.tr-total i {
  margin-left: 6px;
  font-style: normal;
  color: var(--accent);
}
.tr-route {
  margin-top: 5px;
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: 11.5px;
  color: var(--muted);
  line-height: 1.6;
  font-variant-numeric: tabular-nums;
}
.tr-leg {
  color: var(--ink-2);
  white-space: nowrap;
}
.tr-leg b {
  color: var(--teal);
  font-weight: 600;
  margin-right: 2px;
}
.tr-wait {
  color: var(--accent);
  white-space: nowrap;
}
.tr-note {
  margin: 8px 0 0;
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.6;
}
</style>
