import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const here = dirname(fileURLToPath(import.meta.url))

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

export default defineConfig({
  plugins: [vue(), emitDataManifest()],
  define: {
    __APP_VERSION__: JSON.stringify(readVersion()),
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
