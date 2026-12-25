/**
 * 数据覆盖层测试：验证「装了更新就用新数据、没装的城市仍读内置、清空能回退」。
 *
 * 运行（在 frontend 目录）：
 *   npx esbuild test/data-overlay.ts --bundle --format=esm --platform=node \
 *     --outfile=.tmp-overlay.mjs && node .tmp-overlay.mjs
 */
import 'fake-indexeddb/auto'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

// 以 frontend 目录为基准（脚本在 frontend 下运行），不依赖 import.meta.url：
// esbuild 打出来的单文件位置和源代码位置不一样，用 url 会算错目录。
const ROOT = process.cwd()
const STATIC_DIR = resolve(ROOT, 'public/static-data')
const BUNDLE = resolve(ROOT, '../release/mobile-data.json')

// 浏览器里是相对路径请求内置 assets，这里用本地文件顶掉
globalThis.fetch = (async (input: any) => {
  const url = String(input).replace(/^https?:\/\/[^/]+\//, '').replace(/^static-data\//, '')
  try {
    const buf = readFileSync(resolve(STATIC_DIR, url))
    return new Response(buf, { status: 200 })
  } catch {
    return new Response('not found', { status: 404 })
  }
}) as any

const { kvClear, kvSetMany, KEY_INDEX, KEY_STATE, cityKey } = await import('../src/dataStore')
const { loadStaticIndex, loadStaticResult, resetStaticCache } = await import('../src/staticdata')

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

const builtin = await loadStaticIndex()
// 城市数随数据扩展（29 → 33），不写死；守住首页快捷十城（两行）都在清单里
const requiredCities = ['深圳', '广州', '北京', '上海', '杭州', '成都', '邵阳', '常州', '西安', '青岛']
const missingCities = requiredCities.filter((c) => !builtin.cities.some((x) => x.city === c))
assert(
  missingCities.length === 0,
  `内置清单含首页快捷十城（实际 ${builtin.cities.length} 城，缺 ${missingCities.join('/') || '无'}）`,
)
const szEntry = builtin.cities.find((c) => c.city === '深圳')
assert(!!szEntry, '内置清单里有深圳')

const base = await loadStaticResult(szEntry!, 3)
console.log(`  内置 深圳 3h = ${base.points.length} 站`)
assert(base.points.length > 50, '内置深圳 3h 有足够站点')

// 伪造一份「新数据」：深圳 3h 少一个站，版本号推到未来
const bundle = JSON.parse(readFileSync(BUNDLE, 'utf-8'))
const fakeCity = JSON.parse(JSON.stringify(bundle.cities['深圳']))
const kept = fakeCity['3'].points.slice(0, -1)
fakeCity['3'].points = kept
fakeCity['3'].station_count = kept.length

const fakeIndex = JSON.parse(JSON.stringify(bundle.index))
fakeIndex.data_version = '209901010000'

// 覆盖层必须同时写状态：读取侧按「状态里的版本 vs 内置版本」决定用哪一层。
// 只写 index 不写状态，会被判定成"没有装过更新"（这正是 0.3.2 修的 bug）。
const written = await kvSetMany({
  [KEY_INDEX]: JSON.stringify(fakeIndex),
  [KEY_STATE]: JSON.stringify({
    data_version: '209901010000',
    generated_at: fakeIndex.generated_at,
    city_count: fakeIndex.cities.length,
    points: fakeIndex.cities.reduce((n: number, c: any) => n + (c.points || 0), 0),
    source: 'remote',
    installed_at: Date.now(),
    checked_at: Date.now(),
  }),
  [cityKey('深圳')]: JSON.stringify(fakeCity),
})
assert(written, 'IndexedDB 单事务写入成功')

resetStaticCache()
const updated = await loadStaticIndex()
assert(updated.data_version === '209901010000', '覆盖后读到新版本号')

const szNew = await loadStaticResult(updated.cities.find((c) => c.city === "深圳")!, 3)
assert(
  szNew.points.length === kept.length,
  `覆盖后深圳 3h = ${kept.length}（实际 ${szNew.points.length}）`,
)
assert(
  !szNew.points.some((p: any) => p.name === base.points[base.points.length - 1].name),
  '被删掉的站点确实没出现（证明读的是覆盖层，不是内置）',
)

// 没被覆盖的城市必须还能读内置，不能因为写了深圳就整体失效
const bj = await loadStaticResult(updated.cities.find((c) => c.city === "北京")!, 3)
assert(bj.points.length > 20, `未覆盖的北京仍可读：3h ${bj.points.length} 站`)

await kvClear()
resetStaticCache()
const restored = await loadStaticIndex()
assert(restored.data_version === builtin.data_version, '清空后回到内置版本')
const szBack = await loadStaticResult(restored.cities.find((c) => c.city === "深圳")!, 3)
assert(szBack.points.length === base.points.length, '清空后深圳恢复内置站数')

// 旧的下载包不能盖住更新的内置数据（应用升级后内置数据可能比用户上次下发的更新）
const staleIndex = JSON.parse(JSON.stringify(fakeIndex))
staleIndex.data_version = '200001010000'
await kvSetMany({
  [KEY_INDEX]: JSON.stringify(staleIndex),
  [KEY_STATE]: JSON.stringify({
    data_version: '200001010000',
    generated_at: staleIndex.generated_at,
    city_count: staleIndex.cities.length,
    points: 0,
    source: 'remote',
    installed_at: Date.now(),
    checked_at: Date.now(),
  }),
})
resetStaticCache()
const afterStale = await loadStaticIndex()
assert(
  afterStale.data_version === builtin.data_version,
  `旧下载包不盖新内置（读到 ${afterStale.data_version}，内置 ${builtin.data_version}）`,
)
await kvClear()
resetStaticCache()

console.log(process.exitCode ? '\n存在失败用例' : '\n全部通过')
