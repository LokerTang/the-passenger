/**
 * 更新链路端到端测试：清单 → 检测 → 下载 → sha256 校验 → 落库 → 生效 → 回退。
 *
 * 用本地文件顶替两个远端 URL，其余代码完全是生产路径（CapacitorHttp 在 node 下
 * 自动走 fetch 分支）。跑法：
 *   npx esbuild test/update-flow.ts --bundle --format=esm --platform=node \
 *     --define:__APP_VERSION__='"0.4.0"' --outfile=.tmp-update.mjs && node .tmp-update.mjs
 */
import 'fake-indexeddb/auto'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

const ROOT = process.cwd()
const STATIC_DIR = resolve(ROOT, 'public/static-data')
const BUNDLE = resolve(ROOT, '../release/mobile-data.json')

const bundleBytes = readFileSync(BUNDLE)
const bundleText = bundleBytes.toString('utf-8')
const realSha = createHash('sha256').update(bundleBytes).digest('hex')

/** 造一份「比内置新一分钟」的完整包，只改版本号，内容与真实数据一致 */
const bundle = JSON.parse(bundleText)
const NEW_VERSION = '299901010000'
bundle.data_version = NEW_VERSION
bundle.index.data_version = NEW_VERSION
const newBundleBytes = Buffer.from(JSON.stringify(bundle), 'utf-8')
const newSha = createHash('sha256').update(newBundleBytes).digest('hex')

const manifest = {
  // 下面会覆盖成 SUPPORTED_SCHEMA：写死数字会在升 schema 时让测试假失败，
  // 真正的"格式版本不匹配"用例单独用未来版本号验证。
  schema: 0,
  data_version: NEW_VERSION,
  generated_at: '2999-01-01 00:00',
  city_count: bundle.index.cities.length,
  points: bundle.index.points ?? bundle.points,
  bundle_url: 'https://example.invalid/mobile-data.json',
  sha256: newSha,
  size: newBundleBytes.length,
  min_app_version: '0.3.1',
  notes: '测试包',
}

let servedBytes = newBundleBytes
let manifestStatus = 200
// 模拟「同域烘焙的旧清单 + CDN 上的新清单」：必须取多源里版本最新的那份
let staleLocalManifest = false

globalThis.fetch = (async (input: any) => {
  const url = String(input)
  if (url.includes('manifest.json')) {
    const isLocal = !/^https?:/.test(url)
    const body = staleLocalManifest && isLocal ? { ...manifest, data_version: '200001010000' } : manifest
    return new Response(JSON.stringify(body), {
      status: manifestStatus,
      headers: { 'Content-Type': 'application/json' },
    })
  }
  if (url.includes('mobile-data.json')) {
    return new Response(servedBytes, { status: 200 })
  }
  const path = url.replace(/^https?:\/\/[^/]+\//, '').replace(/^static-data\//, '')
  try {
    return new Response(readFileSync(resolve(STATIC_DIR, path)), { status: 200 })
  } catch {
    return new Response('not found', { status: 404 })
  }
}) as any

const {
  MANIFEST_URL,
  LOCAL_MANIFEST_URL,
  SUPPORTED_SCHEMA,
  manifestSources,
  applyUpdate,
  checkForUpdate,
  currentDataInfo,
  resetToBuiltin,
} = await import('../src/dataUpdate')
manifest.schema = SUPPORTED_SCHEMA
const { loadStaticIndex, loadStaticResult, resetStaticCache } = await import('../src/staticdata')

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

// 把清单地址指向本地 mock
assert(MANIFEST_URL.includes('gitee.com'), '清单地址是 Gitee raw 固定路径')

// 清单来源按平台拆开：APK 只读 Gitee raw（同域相对地址在原生网络层读不到，或读到构建时旧清单）
assert(
  manifestSources(true)[0] === MANIFEST_URL && manifestSources(true).length >= 2,
  `原生 App 优先 Gitee 清单并有兜底源（实际 ${JSON.stringify(manifestSources(true))}）`,
)
assert(
  manifestSources(false)[0] === LOCAL_MANIFEST_URL &&
    manifestSources(false).some((u) => u.includes('jsdelivr.net')),
  `网页 PWA 读同域清单 + 带 CORS 的 CDN 镜像（实际 ${JSON.stringify(manifestSources(false))}）`,
)

const before = await currentDataInfo()
assert(before?.source === 'builtin', `初始来源是内置（实际 ${before?.source}）`)
console.log(`  内置版本 ${before?.data_version} / ${before?.city_count} 城`)

// 1. 正常检测（同域清单滞后时，仍要取 CDN 上更新的那份）
staleLocalManifest = true
const r1 = await checkForUpdate(true)
staleLocalManifest = false
assert(!r1.error, `检测无错误${r1.error ? '：' + r1.error : ''}`)
assert(r1.hasUpdate, '识别到有新数据')
assert(r1.remote?.data_version === NEW_VERSION, `多源取最新版（实际 ${r1.remote?.data_version}）`)

// 2. 校验失败必须不落库
servedBytes = Buffer.concat([newBundleBytes, Buffer.from(' ')])
const badManifestSha = manifest.sha256
let failed = ''
try {
  await applyUpdate(manifest, () => {})
} catch (e: any) {
  failed = e?.message || ''
}
assert(/校验失败/.test(failed), `sha256 不匹配时拒绝写入（${failed || '没有报错'}）`)
const afterBad = await currentDataInfo()
assert(afterBad?.source === 'builtin', '校验失败后仍是内置数据，没被污染')
assert(manifest.sha256 === badManifestSha, '清单未被测试改动')

// 3. 正常安装
servedBytes = newBundleBytes
const phases: string[] = []
await applyUpdate(manifest, (p) => {
  if (!phases.includes(p.phase)) phases.push(p.phase)
})
assert(phases.join(',') === 'download,verify,write', `进度阶段齐全（${phases.join(',')}）`)

const after = await currentDataInfo()
assert(after?.source === 'remote', '安装后来源标记为 remote')
assert(after?.data_version === NEW_VERSION, `版本号已是 ${NEW_VERSION}`)
assert(after?.city_count === bundle.index.cities.length, '城市数与包一致')

resetStaticCache()
const idx = await loadStaticIndex()
assert(idx.data_version === NEW_VERSION, '清单立刻读到新版本（无需重启）')
const sz = await loadStaticResult(idx.cities.find((c) => c.city === '深圳')!, 3)
// 期望值从包里取，不写死数字：数据每发布一次站点数就会变（57→58 已经踩过一次）
const expectedSz = bundle.cities['深圳']['3'].points.length
assert(sz.points.length === expectedSz, `新数据可用：深圳 3h ${sz.points.length} 站`)

// 3.5 未来格式的数据包必须被拒收，不能装进去把界面打空
const futureSchema = manifest.schema
manifest.schema = SUPPORTED_SCHEMA + 1
const rFuture = await checkForUpdate(true)
assert(!!rFuture.error && !rFuture.hasUpdate, `陌生 schema 直接拒收（${rFuture.error || '没有报错'}）`)
const afterFuture = await currentDataInfo()
assert(afterFuture?.data_version === NEW_VERSION, '拒收后仍是已装的那份数据')
manifest.schema = futureSchema

// 4. 版本相同就不该提示更新
const r2 = await checkForUpdate(true)
assert(!r2.hasUpdate, '已是该版本时不再提示更新')

// 5. 回退
await resetToBuiltin()
const back = await currentDataInfo()
assert(back?.source === 'builtin', '恢复后回到内置')
const idx2 = await loadStaticIndex()
assert(idx2.data_version === before!.data_version, '恢复后版本号回内置')

// 6. 清单 404 不能崩
manifestStatus = 404
const r3 = await checkForUpdate(true)
assert(!!r3.error && !r3.hasUpdate, `清单不可达时给出错误且不误报更新（${r3.error}）`)

console.log(process.exitCode ? '\n存在失败用例' : '\n全部通过')
