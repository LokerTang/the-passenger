/// <reference types="vite/client" />

/** 由 vite.config.ts 从仓库根 version.json 注入 */
declare const __APP_VERSION__: string

interface ImportMetaEnv {
  readonly VITE_STATIC?: string
}
