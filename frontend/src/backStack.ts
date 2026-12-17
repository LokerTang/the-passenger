/**
 * Android 物理返回键的返回栈（纯逻辑，方便 node 下直接测）。
 *
 * 页面里各层（抽屉、选择器、结果页…）各自登记一个「我能处理返回吗」的处理器；
 * 按下返回键时从后往前问，第一个返回 true 的算处理掉，全部 false 才退出应用。
 * 放在独立模块是为了不把 Capacitor 依赖带进测试。
 */
export type BackHandler = () => boolean

const stack: BackHandler[] = []

/** 登记一个处理器，返回注销函数（组件卸载时调用） */
export function pushBackHandler(handler: BackHandler): () => void {
  stack.push(handler)
  return () => {
    const i = stack.lastIndexOf(handler)
    if (i >= 0) stack.splice(i, 1)
  }
}

/** 返回 true 表示这层已经消费了返回键，调用方不要退出应用 */
export function handleBack(): boolean {
  for (let i = stack.length - 1; i >= 0; i -= 1) {
    try {
      if (stack[i]()) return true
    } catch {
      /* 某一层处理器抛错不能拖垮返回键 */
    }
  }
  return false
}

/** 仅测试用：清空返回栈 */
export function resetBackStack(): void {
  stack.length = 0
}
