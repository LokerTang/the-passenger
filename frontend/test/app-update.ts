/**
 * Android 应用内更新纯逻辑：版本比较、清单判定、下载源顺序、多源取最新。
 *
 * 不发真实网络请求，用 mock fetch 顶替远端 version.json。
 */
const fetched: string[] = []
globalThis.fetch = (async (input: any) => {
  const url = String(input)
  fetched.push(url)
  if (url.includes('stale.example')) {
    return new Response(
      JSON.stringify({ version: '0.6.9', android: { version_code: 690, name: 'a.apk', url: 'https://stale/a.apk' } }),
      { status: 200 },
    )
  }
  if (url.includes('bad.example')) return new Response('not json', { status: 200 })
  return new Response(
    JSON.stringify({
      version: '0.7.0',
      notes: ['应用内更新', '- 快捷城市两行'],
      page: 'https://gitee.com/loker2077/the-passenger/releases/tag/v0.7.0',
      android: {
        version: '0.7.0',
        version_code: 700,
        name: 'ThePassenger-v0.7.0-android.apk',
        url: 'https://gitee.com/loker2077/the-passenger/releases/download/v0.7.0/ThePassenger-v0.7.0-android.apk',
        size: 1234567,
        sha256: 'a'.repeat(64),
        mirrors: ['https://github.com/LokerTang/the-passenger/releases/download/v0.7.0/ThePassenger-v0.7.0-android.apk'],
      },
    }),
    { status: 200 },
  )
}) as any

const {
  compareVersions,
  versionCodeOf,
  evaluateAppUpdate,
  androidPackageSources,
  fetchVersionManifest,
} = await import('../src/appUpdate')

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

assert(compareVersions('0.7.0', '0.6.5') > 0, '0.7.0 比 0.6.5 新')
assert(compareVersions('0.10.0', '0.9.9') > 0, '按数字段比较而非字符串（0.10.0 > 0.9.9）')
assert(compareVersions('0.7.0', '0.7.0') === 0, '相同版本相等')
assert(versionCodeOf('0.7.0') === 700, 'versionCode 公式与 gradle 一致（0.7.0 → 700）')
assert(versionCodeOf('0.6.5') === 650, 'versionCode 公式兼容旧版（0.6.5 → 650）')

const manifest = {
  version: '0.7.0',
  notes: ['应用内更新', '- 快捷城市两行'],
  page: 'https://example/page',
  android: {
    version: '0.7.0',
    version_code: 700,
    name: 'ThePassenger-v0.7.0-android.apk',
    url: 'https://gitee.example/apk',
    size: 100,
    sha256: 'b'.repeat(64),
    mirrors: ['https://github.example/apk', 'https://gitee.example/apk', ''],
  },
}

const older = evaluateAppUpdate({ versionName: '0.6.5', versionCode: 650 }, manifest)
assert(older.ok && older.hasUpdate, '本机 650 看到远端 700 提示有更新')
assert(older.apk?.name === 'ThePassenger-v0.7.0-android.apk', '带出 APK 信息供下载')
assert(older.notes.join('|') === '应用内更新|快捷城市两行', '更新说明数组与短横线都可解析')

const same = evaluateAppUpdate({ versionName: '0.7.0', versionCode: 700 }, manifest)
assert(same.ok && !same.hasUpdate && same.apk === null, '已是 700 不再提示更新')

const newerLocal = evaluateAppUpdate({ versionName: '0.7.1', versionCode: 710 }, manifest)
assert(!newerLocal.hasUpdate, '本机版本更高时不会误报旧版更新')

const noAndroid = evaluateAppUpdate(
  { versionName: '0.6.5', versionCode: 650 },
  { version: '0.7.0' },
)
assert(!noAndroid.ok && /Android/.test(noAndroid.error || ''), '清单缺少 android 块时明确报错')

assert(
  androidPackageSources(manifest.android).join(',') ===
    'https://gitee.example/apk,https://github.example/apk',
  '下载源主源在前、镜像去重并过滤空值',
)

const best = await fetchVersionManifest(['https://stale.example/version.json', 'https://bad.example/v.json', 'https://fresh.example/version.json'])
assert(best.version === '0.7.0', `多源并行取版本最高的清单（实际 ${best.version}）`)
assert(fetched.length === 3, '所有候选源都会被尝试')

console.log(process.exitCode ? '\n存在失败用例' : '\n全部通过')
