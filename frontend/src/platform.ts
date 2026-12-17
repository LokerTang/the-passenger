/**
 * 运行时平台能力（原生 APK / 网页 PWA / 桌面），集中放在一处判断。
 *
 * 之前每个模块各自读全局 `Capacitor` 或 `import.meta.env`，桌面端误注册 SW、
 * 网页 PWA 露出离线数据更新入口都是这么来的。
 */
import { Capacitor } from '@capacitor/core'

export function isNativeApp(): boolean {
  try {
    return Capacitor.isNativePlatform()
  } catch {
    return false
  }
}
