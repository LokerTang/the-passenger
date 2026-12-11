#!/usr/bin/env node
/**
 * 把 frontend/dist 发到 Cloudflare Pages。
 *
 * 为什么不直接用 `npx wrangler pages deploy`：它不会问你「这是不是正确的包」。
 * `make_release.py` 会把 dist 换成桌面版，忘了重建就发出去，得到的是一个
 * 界面能开、每次查询都失败的站。这个脚本先检查 dist/build-meta.json
 * 确认是移动（静态）包，再检查文件数与单文件大小是否超 Pages 免费档上限，
 * 最后才调用 wrangler。
 *
 * 用法：
 *   node tools/deploy_pages.mjs --project the-passenger --dry-run   # 只检查
 *   node tools/deploy_pages.mjs --project the-passenger             # 真发
 *   node tools/deploy_pages.mjs --project the-passenger --branch main
 *
 * 前置（只在第一次换托管时需要）：
 *   npm i -D wrangler          # 在 frontend/ 下
 *   npx wrangler login         # 浏览器授权
 *   npx wrangler pages project create the-passenger --production-branch=main
 *
 * 详细步骤与迁移注意见 docs/cloudflare-pages-runbook.md。
 */

import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '..')

/** Pages 免费档的硬上限（2026-08 官方价目）：文件数 20000，单文件 25 MiB */
const MAX_FILES = 20000
const MAX_FILE_BYTES = 25 * 1024 * 1024

function parseArgs(argv) {
  const out = { project: '', dir: resolve(root, 'frontend', 'dist'), branch: 'main', dryRun: false }
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i]
    if (a === '--project') out.project = argv[++i] || ''
    else if (a === '--dir') out.dir = resolve(argv[++i] || '')
    else if (a === '--branch') out.branch = argv[++i] || 'main'
    else if (a === '--dry-run') out.dryRun = true
    else if (a === '--help' || a === '-h') {
      console.log('用法：node tools/deploy_pages.mjs --project <名称> [--dir <目录>] [--branch main] [--dry-run]')
      process.exit(0)
    } else {
      console.error(`不认识的参数：${a}`)
      process.exit(2)
    }
  }
  return out
}

function fail(msg) {
  console.error(`\n✘ ${msg}\n`)
  process.exit(1)
}

/** 递归统计：文件数、总体积、最大单文件 */
function scan(dir) {
  let files = 0
  let bytes = 0
  let biggest = { name: '', size: 0 }
  const walk = (d) => {
    for (const entry of readdirSync(d, { withFileTypes: true })) {
      const p = join(d, entry.name)
      if (entry.isDirectory()) {
        walk(p)
      } else {
        const s = statSync(p).size
        files += 1
        bytes += s
        if (s > biggest.size) biggest = { name: p.slice(dir.length + 1), size: s }
      }
    }
  }
  walk(dir)
  return { files, bytes, biggest }
}

const args = parseArgs(process.argv.slice(2))
if (!args.project) fail('缺 --project。就是 Cloudflare 上那个 Pages 项目名，例如 the-passenger')

if (!existsSync(args.dir)) fail(`目录不存在：${args.dir}\n先构建：cd frontend && APP_VERSION=<版本> npm run build:mobile`)

for (const required of ['index.html', 'sw.js', 'manifest.json']) {
  if (!existsSync(join(args.dir, required))) {
    fail(`${args.dir} 里没有 ${required} —— 这不像是完整的移动包，先 npm run build:mobile`)
  }
}

const metaPath = join(args.dir, 'build-meta.json')
if (!existsSync(metaPath)) {
  fail(
    'dist 里没有 build-meta.json（0.4.0 之后才有的标记）。先重建：\n' +
      '  cd frontend && APP_VERSION=<版本> npm run build:mobile',
  )
}
let meta
try {
  meta = JSON.parse(readFileSync(metaPath, 'utf-8'))
} catch (e) {
  fail(`build-meta.json 读不出来：${e.message}`)
}
if (!meta.static) {
  fail(
    `这是一份「${meta.mode || '未知'}」构建，不是移动包（static=false）。\n` +
      '`make_release.py` 会把 dist 换成桌面版 —— 发出去的话查询全都会失败。\n' +
      '重建：cd frontend && APP_VERSION=' + (meta.version || '<版本>') + ' npm run build:mobile',
  )
}

const { files, bytes, biggest } = scan(args.dir)
console.log('dist 体检')
console.log(`  版本       ${meta.version}`)
console.log(`  模式       ${meta.mode}（static=${meta.static}）`)
console.log(`  构建时间   ${meta.built_at}`)
console.log(`  文件数     ${files} / ${MAX_FILES}`)
console.log(`  总体积     ${(bytes / 1048576).toFixed(1)} MB（带宽不计费）`)
console.log(`  最大文件   ${biggest.name}  ${(biggest.size / 1048576).toFixed(2)} MB / 25 MB`)

if (files > MAX_FILES) fail(`文件数 ${files} 超出 Pages 免费档上限 ${MAX_FILES}`)
if (biggest.size > MAX_FILE_BYTES) {
  fail(`单文件 ${biggest.name} 超过 25 MiB，Pages 会拒收。大文件要放 R2 或改成按需拉取`)
}

if (args.dryRun) {
  console.log('\n✔ 检查通过（--dry-run，没有上传）')
  process.exit(0)
}

const npx = process.platform === 'win32' ? 'npx.cmd' : 'npx'
const cmd = [
  'wrangler',
  'pages',
  'deploy',
  args.dir,
  '--project-name',
  args.project,
  '--branch',
  args.branch,
  // 发布不在 git 提交上：make_release 的"release: vX"提交是有的，但 PWA 常常
  // 是在重建之后单独部署，工作区可能还有未提交的改动，不加这个会被 wrangler 拦
  '--commit-dirty=true',
]

console.log(`\n→ ${npx} ${cmd.join(' ')}\n`)
const res = spawnSync(npx, cmd, { cwd: root, stdio: 'inherit' })
if (res.error) {
  if (res.error.code === 'ENOENT') {
    fail('找不到 npx。')
  }
  fail(`wrangler 启动失败：${res.error.message}`)
}
if (res.status !== 0) {
  console.error(
    `\n✘ wrangler 退出码 ${res.status}。常见原因：\n` +
      '  · 还没登录：npx wrangler login（浏览器授权，国内可能要多试几次）\n' +
      '  · 项目不存在：npx wrangler pages project create ' +
      args.project +
      ' --production-branch=main\n' +
      '  · 没装：在 frontend/ 下 npm i -D wrangler\n',
  )
  process.exit(res.status || 1)
}

console.log('\n✔ 已部署。用 tools/pwa_check.mjs 验一遍（含断网重开）：')
console.log(`  node tools/pwa_check.mjs --url "https://<项目>.pages.dev/?mobile=1"`)
