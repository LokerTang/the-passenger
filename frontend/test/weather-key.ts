/**
 * 天气索引：省|市|县 复合键。
 *
 * 旧实现用县名当 Map 键：全国大量同名区县（鼓楼区、城区、新城区…），
 * 同一份结果里跨市同名时列表/抽屉会拿到另一个县的天气。
 */
import { buildWeatherMap, cardWeatherKey, coordKey, pointWeatherKey } from '../src/weatherIndex'
import type { WeatherPoint } from '../src/weather'

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

function wx(temp: number): WeatherPoint {
  return {
    lng: 0,
    lat: 0,
    temp,
    code: 1,
    text: '晴',
    icon: '',
    kind: 'sun',
    is_day: true,
  }
}

const fz = { province: '福建省', city: '福州市', place: '鼓楼区', lng: 119.3, lat: 26.08 }
const nj = { province: '江苏省', city: '南京市', place: '鼓楼区', lng: 118.78, lat: 32.06 }
const fzOther = { province: '福建省', city: '福州市', place: '台江区', lng: 119.31, lat: 26.06 }

assert(pointWeatherKey(fz) !== pointWeatherKey(nj), '同名「鼓楼区」跨市键不同')
assert(pointWeatherKey(fz) === '福建省|福州市|鼓楼区', `点键是省|市|县（实际 ${pointWeatherKey(fz)}）`)
assert(
  cardWeatherKey({ province: '福建省', city: '福州市', county: '鼓楼区' }) === pointWeatherKey(fz),
  '列表卡片键与结果点键一致',
)

const byCoord = new Map<string, WeatherPoint>([
  [coordKey(fz.lng, fz.lat), wx(21)],
  [coordKey(nj.lng, nj.lat), wx(9)],
  [coordKey(fzOther.lng, fzOther.lat), wx(22)],
])
const map = buildWeatherMap([fz, nj, fzOther], byCoord)

assert(map.size === 3, `三个县各自入表（实际 ${map.size}）`)
assert(
  map.get(cardWeatherKey({ province: '福建省', city: '福州市', county: '鼓楼区' }))?.temp === 21,
  '福州鼓楼拿 21°（不会被南京鼓楼覆盖）',
)
assert(
  map.get(cardWeatherKey({ province: '江苏省', city: '南京市', county: '鼓楼区' }))?.temp === 9,
  '南京鼓楼拿 9°',
)
assert(
  cardWeatherKey({ province: '江苏省', city: '南京市', county: '台江区' }) !== cardWeatherKey(fzOther),
  '同名县在不同省也不会串',
)
assert(
  cardWeatherKey({ province: '福建省', city: '福州市', county: '鼓楼区' }) !==
    cardWeatherKey({ province: '福建省', city: '厦门市', county: '鼓楼区' }),
  '同省内不同市同名区县键不同',
)

// 坐标按 2 位小数对齐（与后端返回坐标精度一致）
const rounded = { ...fz, lng: 119.304, lat: 26.081 }
const map2 = buildWeatherMap([rounded], byCoord)
assert(map2.get(pointWeatherKey(rounded))?.temp === 21, '坐标按两位小数对齐取到天气')

// 同一个键只取第一个，不被后续重复条目覆盖
const dup = buildWeatherMap([fz, { ...fz }], new Map([[coordKey(fz.lng, fz.lat), wx(30)]]))
assert(dup.size === 1 && dup.get(pointWeatherKey(fz))?.temp === 30, '重复键只保留一条')

// 响应里没有对应坐标时跳过，不塞空值
const missing = buildWeatherMap([fz], new Map())
assert(missing.size === 0, '缺坐标的县不入表')
