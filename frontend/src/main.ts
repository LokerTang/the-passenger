import { createApp } from 'vue'
import App from './App.vue'
import './styles.css'
import { initTheme } from './theme'
import { initPwa } from './pwa'

// 静态包（移动端）才还原上次选的外观；桌面端锁在日常配色，连读都不读。
// 放在 mount 之前：先画浅色再跳深色，会闪一下。
if (import.meta.env.VITE_STATIC === '1') initTheme()

createApp(App).mount('#app')
initPwa()
