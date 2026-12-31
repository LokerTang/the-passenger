/** 周末去哪儿（盲盒）纯逻辑回归：候选池、打分、确定性抽样、放宽、日期、深链。 */
import {
  buildBlindLink,
  buildPool,
  drawBlindBox,
  findSharedCandidate,
  hashSeed,
  mulberry32,
  nextWeekendDate,
  scoreCandidate,
  shiftDate,
} from '../src/blindBox'
import { parseDeepLink } from '../src/queryParams'

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

function station(name: string, minutes: number, price: number, trains: number, first = '06:30', last = '22:00') {
  return {
    station: name,
    code: name,
    city: '测试市',
    county: '测试县',
    province: '测试省',
    minutes,
    price,
    discount: null,
    train_count: trains,
    first_dep: first,
    last_dep: last,
    precision: 'station',
  }
}

function county(name: string, minutes: number, price: number, stations: any[]) {
  return { county: name, minutes, price, station_count: stations.length, stations }
}

const block = {
  reference_date: '2026-12-29',
  station_count: 9,
  county_count: 4,
  groups: [
    {
      province: '广东省',
      cities: [
        {
          city: '深圳市',
          minutes: 10,
          station_count: 1,
          counties: [county('南山区', 10, 2, [station('深圳北', 10, 2, 200)])],
        },
        {
          city: '惠州市',
          minutes: 30,
          station_count: 4,
          counties: [
            county('惠东县', 80, 40, [
              station('惠东南', 80, 40, 30, '07:00', '21:00'),
              station('惠东', 85, 35, 20, '08:00', '20:00'),
            ]),
            county('惠城区', 30, 15, [station('惠州北', 30, 15, 60)]),
          ],
        },
      ],
    },
    {
      province: '广西壮族自治区',
      cities: [
        {
          city: '桂林市',
          minutes: 120,
          station_count: 1,
          counties: [county('阳朔县', 120, 80, [station('阳朔', 120, 80, 25)])],
        },
      ],
    },
  ],
  transfers: [
    {
      station: '博罗',
      city: '惠州市',
      county: '博罗县',
      province: '广东省',
      minutes: 110,
      wait: 25,
      hub: '广州市',
      hub_station: '广州南',
      price: 50,
      estimated: true,
    },
    {
      // 同县已有直达 → 必须被忽略，不覆盖直达
      station: '惠东',
      city: '惠州市',
      county: '惠东县',
      province: '广东省',
      minutes: 95,
      wait: 20,
      hub: '广州市',
      hub_station: '广州南',
      price: 45,
      estimated: true,
    },
  ],
}

// ---------- 候选池 ----------
const pool = buildPool(block, '深圳')
assert(pool.length === 4, `排除同城后 3 个直达县 + 1 个中转县（实际 ${pool.length}）`)
const hd = pool.find((c) => c.county === '惠东县')!
assert(!!hd && hd.direct && hd.minutes === 80 && hd.price === 40, '同县多站取最快/对应票价')
assert(hd.station === '惠东南' && hd.trains === 30, '主推站取最快且记录县内最大车次')
assert(hd.firstDep === '07:00' && hd.lastDep === '21:00', '首末班汇总县内各站')
assert(hd.key === '广东省|惠州市|惠东县', 'key 与 storage placeKey 同格式')
assert(!pool.some((c) => c.city === '深圳市'), '出发城市本身被排除')
const bl = pool.find((c) => c.county === '博罗县')!
assert(!!bl && !bl.direct && bl.hubStation === '广州南' && bl.transferWait === 25, '中转估算补入且保留枢纽信息')
assert(pool.filter((c) => c.county === '惠东县').length === 1, '同县直达优先、不重复')

const avoided = buildPool(block, '深圳', ['广东省|惠州市|惠东县'], true)
assert(avoided.length === 3 && !avoided.some((c) => c.county === '惠东县'), '开启避开去过时排除对应县')
assert(buildPool(block, '深圳', ['广东省|惠州市|惠东县'], false).length === 4, '关闭避开时仍包含去过县')

// ---------- 打分 ----------
const all = buildPool(block, '深圳')
const scoreBefore = scoreCandidate(hd, all)
const transfer = all.find((c) => !c.direct)!
assert(transfer && !transfer.direct && scoreCandidate(transfer, all) < scoreBefore, '中转估算按 0.65 降权')
const longTrip = { ...hd, minutes: 420 }
assert(scoreCandidate(longTrip, all) < scoreBefore, '车程过长分数降低')

// ---------- 确定性抽取 ----------
const opts = { blocks: { '3': block }, hours: 3, origin: '深圳', date: '2027-01-02', round: 0 }
const a = drawBlindBox(opts)
const b = drawBlindBox(opts)
assert(!!a && a.candidate.key === b?.candidate.key, '相同 seed（origin|hours|date|round）结果可复现')
assert(a!.referenceDate === '2026-12-29' && a!.widenedTo === 3, '返回参考日期与实际档位')
assert(!!drawBlindBox({ ...opts, round: 1 }), '换一个（round+1）仍能产出单主选')
// shownKeys 用尽时回退到全池，不会抽空
const allKeys = all.map((c) => c.key)
const exhausted = drawBlindBox({ ...opts, shownKeys: allKeys })
assert(!!exhausted && allKeys.includes(exhausted.candidate.key), '已展示集合覆盖全池时回退，不返回空')
assert(hashSeed('深圳|3|2027-01-02|0') === hashSeed('深圳|3|2027-01-02|0'), 'hashSeed 确定')
const rng = mulberry32(123)
assert(rng() === mulberry32(123)(), 'mulberry32 可复现')

// 放宽时长：1h 档只有 1 个候选 → 自动找 2h 档（3 个候选）
const tiny1 = {
  reference_date: '2026-12-29',
  groups: [{ province: '广东省', cities: [{ city: '惠州市', counties: [county('惠东县', 50, 40, [station('惠东南', 50, 40, 30)])] }] }],
  transfers: [],
}
const full2 = {
  reference_date: '2026-12-28',
  groups: [
    ...tiny1.groups,
    {
      province: '广西壮族自治区',
      cities: [
        { city: '桂林市', counties: [county('阳朔县', 100, 80, [station('阳朔', 100, 80, 20)])] },
        { city: '柳州市', counties: [county('三江县', 110, 70, [station('三江南', 110, 70, 15)])] },
      ],
    },
  ],
  transfers: [],
}
const widened = drawBlindBox({ blocks: { '1': tiny1, '2': full2 }, hours: 1, origin: '深圳', date: '2027-01-02', round: 0 })
assert(widened && widened.widenedFrom === 1 && widened.widenedTo === 2, '候选不足自动放宽一档')
assert(widened!.candidate.key.startsWith('广西壮族自治区|'), '放宽后从更大档位抽取')

// 开了避开但全部去过 → 自动忽略避让并标记
const onlyVisited = buildPool(full2, '深圳').map((c) => c.key)
const relaxed = drawBlindBox({
  blocks: { '2': full2 },
  hours: 2,
  origin: '深圳',
  date: '2027-01-02',
  round: 0,
  visited: onlyVisited,
  avoidVisited: true,
})
assert(!!relaxed && relaxed.relaxedVisited === true, '避开后为空时自动忽略过滤并标注')

// 分享找回主选
const found = findSharedCandidate({ '3': block }, 3, '深圳', '广东省|惠州市|博罗县')
assert(found?.candidate.county === '博罗县' && found.hours === 3, '按 key 找回分享的主选（含中转县）')
assert(findSharedCandidate({ '3': block }, 3, '深圳', '不存在|的|地方') === null, '无效分享目的地返回 null')

// ---------- 日期 ----------
const sat = new Date(2026, 11, 26, 12, 0, 0) // 2026-12-26 周六
assert(nextWeekendDate(sat) === '2026-12-26', '周六当天默认今天')
const mon = new Date(2026, 11, 28, 12, 0, 0) // 周一
assert(nextWeekendDate(mon) === '2027-01-02', '工作日默认下一个周六')
const sun = new Date(2026, 11, 27, 12, 0, 0) // 周日
assert(nextWeekendDate(sun) === '2027-01-02', '周日默认下周六')
const fri = new Date(2027, 0, 1, 12, 0, 0) // 2027-01-01 周五 → 次日周六
assert(nextWeekendDate(fri) === '2027-01-02', '周五默认次日周六（任何一天的下个周六都在 15 天预售窗内）')
assert(shiftDate('2027-01-02', 1) === '2027-01-03', '日期步进 +1')
assert(shiftDate('2026-12-31', -5) === '2026-12-31', '日期步进不越过今天')

// ---------- 深链 ----------
const link = parseDeepLink('?box=1&q=%E6%B7%B1%E5%9C%B3&h=3&d=2027-01-02&to=%E5%B9%BF%E4%B8%9C%E7%9C%81%7C%E6%83%A0%E5%B7%9E%E5%B8%82%7C%E6%83%A0%E4%B8%9C%E5%8E%BF', new Date(2027, 0, 1))
assert(link.box === true && link.to === '广东省|惠州市|惠东县' && link.origin === '深圳' && link.hours === 3, '盲盒深链解析 q/h/d/to/box')
const badLink = parseDeepLink('?box=1&to=bad', new Date(2027, 0, 1))
assert(badLink.box === true && badLink.to === undefined, '非法 to 丢弃')
const url = buildBlindLink('https://example.com/?sharecode=x', {
  origin: '深圳',
  hours: 3,
  date: '2027-01-02',
  key: '广东省|惠州市|惠东县',
})
const roundTrip = parseDeepLink(new URL(url).search, new Date(2027, 0, 1))
assert(roundTrip.box && roundTrip.to === '广东省|惠州市|惠东县' && roundTrip.origin === '深圳', '分享链接编码 → 解析往返一致')
