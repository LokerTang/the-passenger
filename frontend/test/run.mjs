/**
 * 跑移动端数据层测试：先打包成单文件（浏览器代码在 node 下跑需要处理 TS 与
 * import.meta），再逐个执行。一条命令：npm run test:data
 */
import { buildSync } from 'esbuild'
import { spawnSync } from 'node:child_process'
import { rmSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))

const cases = [
  { entry: 'test/data-overlay.ts', out: '.tmp-overlay.mjs', define: {} },
  {
    entry: 'test/update-flow.ts',
    out: '.tmp-update.mjs',
    define: { __APP_VERSION__: '"0.4.0"' },
  },
  { entry: 'test/weather-key.ts', out: '.tmp-weather.mjs', define: {} },
  { entry: 'test/back-stack.ts', out: '.tmp-back.mjs', define: {} },
]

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
