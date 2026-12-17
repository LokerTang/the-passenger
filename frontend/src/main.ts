import { createApp } from 'vue'
import App from './App.vue'
import './styles.css'
import { initTheme } from './theme'
import { initPwa } from './pwa'
import { installBackButton } from './backButton'
import { initAnalytics } from './analytics'

// 静态包（移动端）才还原上次选的外观；桌面端锁在日常配色，连读都不读。
// 放在 mount 之前：先画浅色再跳深色，会闪一下。
if (import.meta.env.VITE_STATIC === '1') initTheme()

createApp(App).mount('#app')
initPwa()
// Android 物理返回键：先交给页面返回栈，没人处理才退出（仅原生 App 生效）
installBackButton()
// 放在 mount 之后：首页先出像素，统计晚一步不影响观感
initAnalytics()
