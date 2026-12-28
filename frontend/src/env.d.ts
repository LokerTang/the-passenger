/// <reference types="vite/client" />

/** 由 vite.config.ts 从仓库根 version.json 注入 */
declare const __APP_VERSION__: string

/** 应用版本 + 内置静态数据版本，用于 Service Worker 缓存桶失效 */
declare const __SHELL_VERSION__: string

interface ImportMetaEnv {
  readonly VITE_STATIC?: string
}
