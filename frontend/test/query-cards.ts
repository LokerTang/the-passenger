/**
 * 纯前端逻辑单测（不依赖静态数据包，CI 也能跑）：
 *   - queryParams：本地日期与分享深链解析
 *   - cards：结果/渐进点 → 卡片与省分组摘要
 *   - weatherIndex：目标日期天气视图与晴好排序
 */
import { localDay, parseDeepLink, validDate } from '../src/queryParams'
import { cardsFromLivePoints, cardsFromResult, groupCards } from '../src/cards'
import { isGoodWeather, weatherLabel, weatherOn, weatherRank } from '../src/weatherIndex'
import type { WeatherPoint } from '../src/api'

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

// ---- queryParams ----
const lateNight = new Date(2026, 11, 21, 0, 30) // 本地 00:30，UTC 仍是前一天
assert(localDay(0, lateNight) === '2026-12-21', `localDay 用本地日历（实际 ${localDay(0, lateNight)}）`)
assert(localDay(1, lateNight) === '2026-12-22', 'localDay(+1) 跨到次日')
assert(validDate('2026-12-21', lateNight), '今天合法')
assert(validDate('2027-01-04', lateNight), '第 14 天合法')
assert(!validDate('2026-12-20', lateNight), '昨天不合法')
assert(!validDate('2027-01-05', lateNight), '第 15 天不合法')
assert(!validDate('2026/12/21', lateNight), '格式不对不合法')

const link = parseDeepLink('?q=%E6%B7%B1%E5%9C%B3&h=4&d=2026-12-25&auto=1', lateNight)
assert(link.hasQuery && link.origin === '深圳' && link.hours === 4 && link.auto, '深链解析完整')
assert(link.date === '2026-12-25', '深链日期合法时保留')
const bad = parseDeepLink('?h=2.5&d=2020-01-01', lateNight)
assert(bad.hours === 3 && bad.date === undefined && bad.hasQuery, '非法值被兜底/丢弃但算深链')
assert(parseDeepLink('', lateNight).hasQuery === false, '空参数不算深链')

// ---- cards ----
const result = {
  groups: [
    {
      province: '广东省',
      cities: [
        {
          city: '惠州市',
          counties: [
            {
              county: '惠东县',
              minutes: 70,
              price: 40,
              stations: [
                { station: '惠东', code: 'HDQ', minutes: 70, price: 40, train_count: 5, first_dep: '07:10', last_dep: '20:00', discount: 0.9 },
                { station: '惠东南', code: 'HDA', minutes: 80, price: 35, train_count: 3, first_dep: '08:00', last_dep: '19:00', discount: null },
              ],
            },
          ],
        },
      ],
    },
  ],
}
const byTime = cardsFromResult(result, 'time')
assert(byTime.length === 1 && byTime[0].county === '惠东县', '完整结果转卡片')
assert(byTime[0].trainCount === 8 && byTime[0].stationCount === 2, '车次/站数汇总口径')
assert(byTime[0].firstDep === '07:10' && byTime[0].lastDep === '20:00', '首末班取全站最值')
assert(byTime[0].discount === 0.9, '折扣取第一个非空')
const byPrice = cardsFromResult(result, 'price')
assert(byPrice[0].price === 40, '按票价排序不报错')
const grouped = groupCards(byPrice)
assert(grouped[0].province === '广东省' && grouped[0].fastest === 70 && grouped[0].minPrice === 40, '省摘要取最小值')

const live = cardsFromLivePoints([
  { name: '肇庆东', place: '鼎湖区', city: '肇庆市', province: '广东省', minutes: 55, price: 45, trains: 6, first_dep: '07:00', last_dep: '21:00' },
  { name: '梧州南', place: '梧州', city: '梧州市', province: '广西壮族自治区', minutes: 90, price: 80, trains: 4 },
])
assert(live.length === 2 && live[0].county === '鼎湖区' && live[0].trainCount === 6, '渐进点转卡片')
assert(live[0].stations[0].station === '肇庆东' && live[0].stationCount === 1, '渐进卡片含合成站点')

// ---- weatherIndex 目标日期 ----
const w: WeatherPoint = {
  lng: 114.1,
  lat: 22.5,
  temp: 20,
  code: 2,
  text: '多云',
  icon: '⛅',
  kind: 'cloud',
  is_day: true,
  days: {
    '2026-12-25': { code: 0, text: '晴', icon: '☀️', kind: 'sun', tmax: 22, tmin: 12, rain: 0 },
    '2026-12-26': { code: 63, text: '中雨', icon: '🌧️', kind: 'rain', tmax: 16, tmin: 10, rain: 80 },
  },
}
const sunny = weatherOn(w, '2026-12-25')
assert(sunny?.kind === 'sun' && sunny.forecast === true && sunny.temp === 22, '有预报时取当天预报')
assert(weatherOn(w, '2026-12-26')?.kind === 'rain', '雨天预报可区分')
assert(weatherOn(w, '2027-01-10') === null, '超出预报窗口返回 null，不拿实况冒充')
assert(weatherOn(w, '')?.kind === 'cloud' && weatherOn(w, '')?.temp === 20, '无日期退回当前实况')

assert(weatherRank(sunny) < weatherRank(weatherOn(w, '2026-12-26')), '晴天排在雨天前')
assert(weatherRank(null) === 9, '无天气排最后')
assert(isGoodWeather(sunny) && !isGoodWeather(weatherOn(w, '2026-12-26')), '晴好判定')
assert(weatherLabel(sunny)!.includes('晴') && weatherLabel(sunny)!.includes('12~22°'), '天气标签含区间温度')
assert(weatherLabel(null) === '', '无天气标签为空')

console.log(process.exitCode ? '\n存在失败用例' : '\n全部通过')
