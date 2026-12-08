import type { CapacitorConfig } from '@capacitor/cli'

/**
 * Android 壳配置。
 *
 * 移动端是「静态只读数据」模式：web 资源里已经打包了 /static-data，
 * 不连任何后端、不联网抓取，所以这里不配 server.url。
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
