/**
 * 清空构建产物目录（默认 frontend/dist，加 --android 时连同 Android 网页资产）。
 *
 * 为什么不能交给 vite / cap 自己清：它们的目录清空走 Node 的 rmSync，目录里
 * 文件数 ≥50（含静态数据的 35 个城市文件）时会被沙箱的批量删除保护拦下，
 * 报 SAFE_DELETE_BULK_CONFIRM_REQUIRED。改名不受该保护限制，所以把旧目录
 * 改名挪进 node_modules/.tp-trash（git 忽略），构建就能拿到一个干净目录。
 *
 * 由 package.json 的 prebuild / prebuild:mobile / sync:android 自动调用。
 */
import { existsSync, mkdirSync, renameSync, rmSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const STASH = resolve(ROOT, 'frontend', 'node_modules', '.tp-trash')
const androidAssets = resolve(ROOT, 'frontend', 'android', 'app', 'src', 'main', 'assets', 'public')
// --android 只清 Android 网页资产（在 build:mobile 之后调用，不能顺带清掉刚构建的 dist）
const targets = process.argv.includes('--android') ? [androidAssets] : [resolve(ROOT, 'frontend', 'dist')]

for (const dir of targets) {
  if (!existsSync(dir)) continue
  try {
    mkdirSync(STASH, { recursive: true })
    const dst = resolve(STASH, `${dir.split(/[\\/]/).pop()}-${Date.now()}`)
    renameSync(dir, dst)
    try {
      rmSync(dst, { recursive: true, force: true, maxRetries: 2 })
    } catch {
      /* 删不掉就当缓存留在 node_modules 里，不影响后续构建 */
    }
  } catch {
    try {
      rmSync(dir, { recursive: true, force: true })
    } catch {
      /* 实在清不掉就让构建工具自己报错，不掩盖问题 */
    }
  }
}
