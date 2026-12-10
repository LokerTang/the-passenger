<script setup lang="ts">
/**
 * 天气标记：一个 14px 的线性图标，代替原来的 emoji。
 *
 * 为什么不用 emoji：emoji 的画风由系统决定，安卓/iOS/桌面各不相同，
 * 而且彩色贴图在低对比的列表里非常抢眼 —— 一行里放一个就够吵了，
 * 一屏十几行看下来全是花点。改成单色描边，颜色跟随文字，安静但可读。
 */
import type { WeatherPoint } from '../weather'

defineProps<{ kind: WeatherPoint['kind'] }>()
</script>

<template>
  <svg class="wxm" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
    <!-- 晴：圆 + 八道光线 -->
    <g v-if="kind === 'sun'" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round">
      <circle cx="8" cy="8" r="3" />
      <path d="M8 1.4v1.6M8 13v1.6M1.4 8h1.6M13 8h1.6M3.3 3.3l1.1 1.1M11.6 11.6l1.1 1.1M12.7 3.3l-1.1 1.1M4.4 11.6l-1.1 1.1" />
    </g>
    <!-- 多云 -->
    <g v-else-if="kind === 'cloud' || kind === 'fog'" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round">
      <path d="M4.6 11.2h6.8a2.1 2.1 0 0 0 .2-4.2 3 3 0 0 0-5.7-.7 2.4 2.4 0 0 0-1.3 4.9z" />
      <path v-if="kind === 'fog'" d="M4 13.2h8" />
    </g>
    <!-- 雨 / 雪 / 雷：同一朵云，下面挂不同的东西 -->
    <g v-else fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round">
      <path d="M4.6 9.6h6.8a2.1 2.1 0 0 0 .2-4.2 3 3 0 0 0-5.7-.7 2.4 2.4 0 0 0-1.3 4.9z" />
      <g v-if="kind === 'rain'">
        <path d="M6 11.4l-.8 2.2M9.4 11.4l-.8 2.2" />
      </g>
      <g v-else-if="kind === 'snow'">
        <path d="M6 11.6v2.2M5 12.7h2M9.6 11.6v2.2M8.6 12.7h2" />
      </g>
      <path v-else d="M8.4 10.4l-1.6 2.2h1.5l-1 2" />
    </g>
  </svg>
</template>

<style scoped>
.wxm {
  flex: none;
  display: block;
}
</style>
