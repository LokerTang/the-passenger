import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const here = dirname(fileURLToPath(import.meta.url))

// public 目录来源：
//   默认 `frontend/public`（日常开发 / 定时任务导出都看这里）
//   TP_PUBLIC_DIR —— 发布脚本（tools/static_sync.py::prepare_publish_public）搭的
//   临时副本，里面放的是「已发布整包」的 static-data。发布构建走这条路，就再也
//   不会把工作目录的 static-data 改回旧包（那会让 build_queue 误判城市滞后）。
const injectedPublic = (process.env.TP_PUBLIC_DIR || '').trim()
const publicDir = injectedPublic ? resolve(injectedPublic) : resolve(here, 'public')

// 版本号来源优先级：
//   1. APP_VERSION 环境变量 —— 发版脚本用它在写清单之前就注入目标版本
//      （脚本是「先构建、后写 version.json」，只读文件会注入上一版，包内版本就落后）
//   2. 仓库根的 version.json —— 日常开发
function readVersion(): string {
  const injected = (process.env.APP_VERSION || '').trim()
  if (injected) return injected
  try {
    const raw = readFileSync(resolve(here, '..', 'version.json'), 'utf-8')
    return JSON.parse(raw).version || '0.0.0'
  } catch {
    return '0.0.0'
  }
}

// Service Worker 的缓存桶版本 = 应用版本 + 当前内置静态数据版本。
// 只发离线数据而不发版时，APP_VERSION 不变；如果 SW 只按版本号命名缓存桶，
// 老用户的 tp-shell / tp-runtime 缓存不会失效，首次打开仍会看到旧数据。
function readShellVersion(): string {
  const app = readVersion()
  try {
    const raw = readFileSync(resolve(publicDir, 'static-data', 'index.json'), 'utf-8')
    const dataVersion = String(JSON.parse(raw).data_version || '').trim()
    return dataVersion ? `${app}-${dataVersion}` : app
  } catch {
    return app
  }
}

/**
 * 把数据清单也打进 dist。
 *
 * 为什么：PWA 里没有原生 HTTP 通道，`gitee.com/.../raw` 的清单不带
 * Access-Control-Allow-Origin，浏览器会拦掉 —— 「检查更新」直接失效。
 * 同域放一份，前端先读它、读不到再回落 Gitee，APK 与网页都能走通。
 */
function emitDataManifest() {
  return {
    name: 'emit-data-manifest',
    apply: 'build' as const,
    buildStart() {
      const src = resolve(here, '..', 'mobile-data', 'manifest.json')
      if (!existsSync(src)) return
      this.emitFile({
        type: 'asset' as const,
        fileName: 'mobile-data/manifest.json',
        source: readFileSync(src),
      })
    },
  }
}

/**
 * 在 dist 里留一张「这是什么包」的小卡片。
 *
 * 起因：`make_release.py` 内部会跑一次 `vite build`（桌面版），把 `frontend/dist`
 * 就地换成桌面包。这时候如果忘记重建移动包就去部署 PWA，发上去的是一份连不上
 * 后端的桌面版 —— 界面能开，但每次查询都失败。光看文件列表分辨不出来：
 * 两个构建的 index.html、sw.js、manifest.json 名字一模一样。
 *
 * 所以构建时就写下 mode，部署脚本（tools/deploy_pages.mjs）据此拒绝错包。
 */
function emitBuildMeta() {
  let mode = ''
  return {
    name: 'emit-build-meta',
    apply: 'build' as const,
    configResolved(cfg: { mode: string }) {
      mode = cfg.mode
    },
    buildStart(this: { emitFile: (f: { type: 'asset'; fileName: string; source: string }) => void }) {
      this.emitFile({
        type: 'asset' as const,
        fileName: 'build-meta.json',
        source:
          JSON.stringify(
            {
              mode,
              static: mode === 'static',
              version: readVersion(),
              built_at: new Date().toISOString(),
            },
            null,
            2,
          ) + '\n',
      })
    },
  }
}

export default defineConfig({
  plugins: [vue(), emitDataManifest(), emitBuildMeta()],
  publicDir,
  define: {
    __APP_VERSION__: JSON.stringify(readVersion()),
    __SHELL_VERSION__: JSON.stringify(readShellVersion()),
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1200,
  },
})
