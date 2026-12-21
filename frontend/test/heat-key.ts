/**
 * 城市热度计数键：必须与 backend/scripts/build_queue.py::heat_key、
 * tools/visit_stats.py::_city_key 完全一致，且满足 Abacus 的键规则
 * （只允许 [A-Za-z0-9_-.]，百分号编码会 400）。
 */
import { cityKey } from '../src/analytics'

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

const KEY_RE = /^[A-Za-z0-9_\-.]{3,64}$/

assert(cityKey('深圳') === 'city-e6b7b1e59cb3', `深圳 → UTF-8 十六进制（实际 ${cityKey('深圳')}）`)
assert(cityKey('深圳市') === cityKey('深圳'), '「市」后缀归一成同一键')
assert(cityKey(' 上海 ') === 'city-e4b88ae6b5b7', '首尾空白与后缀都归一')
assert(cityKey('') === '', '空城市不产生键')
assert(cityKey('市') === '', '只有后缀也不产生键')
assert(!cityKey('深圳').includes('%'), '键里不能出现百分号编码')

for (const city of ['深圳', '北京', '上海', '呼和浩特', '乌鲁木齐', '香港特别行政区']) {
  const key = cityKey(city)
  assert(KEY_RE.test(key), `${city} 的键符合 Abacus 规则且 ≤64 字符（${key}）`)
}
