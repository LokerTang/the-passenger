/**
 * Android 物理返回键的返回栈：从后往前问，第一个消费的生效；
 * 全部 false 才由 backButton.ts 退出应用。
 */
import { handleBack, pushBackHandler, resetBackStack } from '../src/backStack'

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

resetBackStack()
assert(handleBack() === false, '空栈返回 false（交给 App.exitApp）')

const calls: string[] = []
const offResults = pushBackHandler(() => {
  calls.push('results')
  return true
})
const offDrawer = pushBackHandler(() => {
  calls.push('drawer')
  return true
})

// 后注册的（更上层）先处理；处理完不继续调下层
assert(handleBack() === true, '有处理器时消费返回键')
assert(calls.join(',') === 'drawer', `只调用最上层处理器（实际 ${calls.join(',')}）`)

// 上层「我不处理」时继续往下找
calls.length = 0
resetBackStack()
pushBackHandler(() => {
  calls.push('results')
  return true
})
pushBackHandler(() => {
  calls.push('picker-inactive')
  return false
})
assert(handleBack() === true, '上层未处理时继续找下层')
assert(calls.join(',') === 'picker-inactive,results', `越过错过的层（实际 ${calls.join(',')}）`)

// 全部未处理 → false
resetBackStack()
pushBackHandler(() => false)
pushBackHandler(() => false)
assert(handleBack() === false, '所有处理器都未消费时返回 false')

// 注销后不再被调用
resetBackStack()
let count = 0
const off = pushBackHandler(() => {
  count += 1
  return true
})
assert(handleBack() === true && count === 1, '注册后生效')
off()
assert(handleBack() === false && count === 1, '注销后不再生效')

// 某一层抛错不能拖垮返回键与其它层
resetBackStack()
pushBackHandler(() => {
  throw new Error('boom')
})
pushBackHandler(() => true)
assert(handleBack() === true, '异常处理器不阻塞后续层')

// 结果页场景：先注册结果页回首页，再注册抽屉关闭；
// 抽屉打开时返回应只关抽屉（抽屉后注册、优先）
resetBackStack()
let view = 'results'
let drawer = 'some'
pushBackHandler(() => {
  if (view !== 'results') return false
  view = 'home'
  return true
})
pushBackHandler(() => {
  if (drawer === null) return false
  drawer = null
  return true
})
handleBack()
assert(view === 'results' && drawer === null, '先关抽屉，结果页保持不动')
handleBack()
assert(view === 'home', '再按一次返回才从结果页回查询页')
assert(handleBack() === false, '首页无浮层时返回 false（退出应用）')
