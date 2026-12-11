/**
 * 外观模式：日常 / 深色 / 跟随系统。
 *
 * 只有移动端（静态包）暴露切换入口，桌面端锁定「日常」—— 桌面是坐在桌前看一屏
 * 数据的产品，没有跟随系统深色的必要，也不该让一次误点把界面变黑。
 *
 * 实现上不提第二套色板：两套颜色都写在 styles.css 的令牌里，这里只负责把
 * `data-theme` 挂到 <html> 上，其余交给 CSS。地图是 canvas，拿不到 CSS 变量，
 * 由 MapPanel 读 computedStyle，并 watch resolvedTheme 重画。
 */
import { ref } from 'vue'

export type ThemeMode = 'light' | 'dark' | 'auto'
export type ResolvedTheme = 'light' | 'dark'

const KEY = 'tp.v1.theme'
const MODES: ThemeMode[] = ['light', 'dark', 'auto']

export const themeMode = ref<ThemeMode>('light')
/** 实际生效的配色（auto 已按系统解算），地图与分享图靠它判断 */
export const resolvedTheme = ref<ResolvedTheme>('light')

const mq =
  typeof window !== 'undefined' ? window.matchMedia('(prefers-color-scheme: dark)') : null

function readStored(): ThemeMode {
  try {
    const v = localStorage.getItem(KEY)
    return MODES.includes(v as ThemeMode) ? (v as ThemeMode) : 'light'
  } catch {
    return 'light'
  }
}

function resolve(mode: ThemeMode): ResolvedTheme {
  if (mode === 'auto') return mq?.matches ? 'dark' : 'light'
  return mode
}

function paint(mode: ThemeMode): void {
  resolvedTheme.value = resolve(mode)
  document.documentElement.dataset.theme = resolvedTheme.value
}

export function setThemeMode(mode: ThemeMode): void {
  themeMode.value = mode
  try {
    localStorage.setItem(KEY, mode)
  } catch {
    /* 隐私模式下写不进去：本次生效，下次回默认，不影响主流程 */
  }
  paint(mode)
}

/** 首帧之前调用：避免先画浅色再跳深色 */
export function initTheme(): void {
  // ?theme=dark 只给验证与截图用（同 ?mobile=1 的路子），不写回存储
  const forced = new URLSearchParams(location.search).get('theme')
  if (forced && MODES.includes(forced as ThemeMode)) {
    themeMode.value = forced as ThemeMode
    paint(themeMode.value)
    return
  }
  themeMode.value = readStored()
  paint(themeMode.value)
  mq?.addEventListener('change', () => {
    // 只有「跟随系统」才响应系统变化；手动选过日常/深色的，系统怎么变都不动
    if (themeMode.value === 'auto') paint('auto')
  })
}

export const THEME_LABEL: Record<ThemeMode, string> = {
  light: '日常',
  dark: '深色',
  auto: '跟随系统',
}
