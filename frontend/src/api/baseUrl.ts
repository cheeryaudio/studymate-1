export function trimTrailingSlashes(value: string): string {
  return value.replace(/\/+$/, '');
}

/**
 * Axios、SSE 与原生资源请求共享的 API 根地址。
 * 完整 URL 支持独立 API 域名；生产环境相对路径统一走同源 nginx。
 */
export function getApiBaseUrl(): string {
  const raw = import.meta.env.VITE_API_URL;
  const value = typeof raw === 'string' ? raw.trim() : '';
  if (!value) return import.meta.env.DEV ? 'http://localhost:8000' : '';
  if (/^https?:\/\//i.test(value)) {
    if (import.meta.env.DEV) return trimTrailingSlashes(value);
    // 生产仅支持同源反代：应用鉴权的 PDF/媒体 GET 依赖 SameSite cookie，跨站 API
    // 无法可靠工作。若误配绝对跨域 URL，回退同源而不是制造半可用状态。
    if (typeof window !== 'undefined') {
      try {
        const target = new URL(value);
        if (target.origin === window.location.origin) return trimTrailingSlashes(value);
      } catch {
        /* 下方统一回退 */
      }
    }
    console.warn('[StudyMate] 生产环境不支持跨域 VITE_API_URL，已回退同源 nginx。');
    return '';
  }
  if (import.meta.env.DEV) {
    console.warn(
      '[StudyMate] VITE_API_URL 为相对路径时无效，已使用 http://localhost:8000。生产构建请留空（同源）或设为完整后端 URL。',
    );
    return 'http://localhost:8000';
  }
  return '';
}

export const API_BASE_URL = getApiBaseUrl();

export function apiUrl(path: string): string {
  return `${API_BASE_URL}${path}`;
}

/** 已下载文献 PDF 预览地址（供 pdf.js / iframe）。 */
export function getPaperPdfUrl(paperId: string): string {
  return apiUrl(`/api/papers/${encodeURIComponent(paperId)}/pdf`);
}
