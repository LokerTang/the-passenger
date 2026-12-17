/**
 * Android 物理返回键：先交给页面里的返回栈，没人处理才退出应用。
 *
 * Capacitor 默认没有注册返回监听时，按返回键直接 finish 当前 Activity ——
 * 结果页、抽屉、选择器打开时按返回会整个退出，而不是退回上一页/关抽屉。
 */
import { App } from '@capacitor/app'
import { isNativeApp } from './platform'
import { handleBack } from './backStack'

let installed = false

export function installBackButton(): void {
  if (installed || !isNativeApp()) return
  installed = true
  App.addListener('backButton', () => {
    if (!handleBack()) App.exitApp()
  }).catch(() => {
    installed = false
  })
}
