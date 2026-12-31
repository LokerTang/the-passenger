/**
 * 跑移动端数据层测试：先打包成单文件（浏览器代码在 node 下跑需要处理 TS 与
 * import.meta），再逐个执行。
 *
 *   npm run test:data            全部（需要本地静态数据包与 release/mobile-data.json）
 *   npm run test:unit            只跑不依赖数据产物的纯逻辑用例（CI 用）
 */
import { buildSync } from 'esbuild'
import { spawnSync } from 'node:child_process'
import { rmSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const unitOnly = process.argv.includes('--unit')

const cases = [
  { entry: 'test/data-overlay.ts', out: '.tmp-overlay.mjs', define: {}, unit: false },
  {
    entry: 'test/update-flow.ts',
    out: '.tmp-update.mjs',
    define: { __APP_VERSION__: '"0.4.0"' },
    unit: false,
  },
  { entry: 'test/weather-key.ts', out: '.tmp-weather.mjs', define: {}, unit: true },
  { entry: 'test/heat-key.ts', out: '.tmp-heat.mjs', define: {}, unit: true },
  { entry: 'test/train-types.ts', out: '.tmp-train-types.mjs', define: {}, unit: true },
  { entry: 'test/back-stack.ts', out: '.tmp-back.mjs', define: {}, unit: true },
  {
    entry: 'test/app-update.ts',
    out: '.tmp-app-update.mjs',
    define: { __APP_VERSION__: '"0.7.0"' },
    unit: true,
  },
  { entry: 'test/query-cards.ts', out: '.tmp-cards.mjs', define: {}, unit: true },
  { entry: 'test/blind-box.ts', out: '.tmp-blindbox.mjs', define: {}, unit: true },
  { entry: 'test/weather-direct.ts', out: '.tmp-wxdirect.mjs', define: {}, unit: true },
].filter((c) => !unitOnly || c.unit)

let failed = 0
for (const c of cases) {
  const out = resolve(HERE, '..', c.out)
  buildSync({
    entryPoints: [resolve(HERE, '..', c.entry)],
    bundle: true,
    format: 'esm',
    platform: 'node',
    outfile: out,
    define: c.define,
    logLevel: 'warning',
  })
  const r = spawnSync(process.execPath, [out], { stdio: 'inherit' })
  if (r.status !== 0) failed += 1
  rmSync(out, { force: true })
}

if (failed) {
  console.error(`\n${failed} 个测试文件失败`)
  process.exit(1)
}
