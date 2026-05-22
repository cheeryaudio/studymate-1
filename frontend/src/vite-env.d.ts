/// <reference types="vite/client" />

declare module '*?url' {
  const src: string;
  export default src;
}

interface ImportMetaEnv {
  /** 完整后端地址 `http(s)://...`；生产与页面同源反代时请留空。勿填 `/api`（会与 `/api/...` 路径重复）。 */
  readonly VITE_API_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
