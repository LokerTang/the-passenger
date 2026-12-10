import type { CapacitorConfig } from '@capacitor/cli'

/**
 * Android 壳配置。
 *
 * 移动端是「静态只读数据」模式：web 资源里已经打包了 /static-data，
 * 不连后端、不联网查询车次，所以这里不配 server.url。
 *
 * 仅有的两处联网：
 *   1. 天气 —— Open-Meteo（fetchWeatherDirect）
 *   2. 「离线数据」更新 —— 从 Gitee 拉整包（约 3MB）
 * 两者都直接用 CapacitorHttp 调 API，不开启 config 里的 CapacitorHttp patch，
 * 免得把内置 assets 的请求也劫持到原生层。
 *
 * 构建流程见 docs/v0.3-规划.md：
 *   VITE_STATIC=1 npm run build && npx cap sync android && cd android && gradlew assembleDebug
 */
const config: CapacitorConfig = {
  appId: 'com.loker2077.thepassenger',
  appName: '高铁旅人',
  webDir: 'dist',
  android: {
    // 离线应用，不需要明文流量
    allowMixedContent: false,
  },
}

export default config
