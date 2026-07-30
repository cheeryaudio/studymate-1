import axios, { type AxiosError } from 'axios';

import {
  getToken,
  useAuthStore,
  waitForPendingCookieLogout,
} from '../stores/authStore';
import { toast } from '../stores/toastStore';
import { API_BASE_URL } from './baseUrl';

export function extractApiErrorDetail(data: { detail?: unknown } | undefined): string | null {
  const detail = data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail.trim();
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object' && 'msg' in item) {
          return String((item as { msg?: unknown }).msg ?? '');
        }
        return '';
      })
      .filter(Boolean);
    if (parts.length) return parts.join('；');
  }
  return null;
}

export function handleExpiredAuth(url = '', failedToken = ''): boolean {
  if (url.includes('/api/auth/')) return false;
  const currentToken = getToken() ?? '';
  // 旧请求属于 token A，而当前已经登录为 token B：只忽略旧 401，不能注销新会话。
  if (!failedToken || failedToken !== currentToken) return true;
  useAuthStore.getState().logout();
  toast.error('登录已过期，请重新登录');
  return true;
}

function headerToken(headers: unknown): string {
  if (!headers || typeof headers !== 'object') return '';
  const maybeHeaders = headers as {
    get?: (name: string) => unknown;
    [key: string]: unknown;
  };
  const viaGet = typeof maybeHeaders.get === 'function'
    ? maybeHeaders.get('X-Auth-Token')
    : undefined;
  return String(viaGet ?? maybeHeaders['X-Auth-Token'] ?? '');
}

export const axiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: 10_000,
  withCredentials: true,
  headers: { 'Content-Type': 'application/json' },
});

axiosInstance.interceptors.request.use(async (config) => {
  if ((config.url ?? '').includes('/api/auth/login')) {
    await waitForPendingCookieLogout();
  }
  const token = getToken();
  if (token) {
    config.headers = config.headers ?? {};
    (config.headers as Record<string, string>)['X-Auth-Token'] = token;
  }
  return config;
});

axiosInstance.interceptors.response.use(
  (response) => response,
  (error: AxiosError<{ detail?: unknown }>) => {
    if (!error.response) {
      const message = error.message || '';
      const isNetwork =
        /network error/i.test(message) ||
        /fetch failed/i.test(message) ||
        /ERR_NETWORK/i.test(message) ||
        /Failed to fetch/i.test(message);
      toast.error(isNetwork ? '无法连接到后端，请确认服务已启动' : message || '请求失败');
      return Promise.reject(error);
    }

    const status = error.response.status;
    const url = error.config?.url || '';
    const failedToken = headerToken(error.config?.headers);
    if (status === 401 && handleExpiredAuth(url, failedToken)) return Promise.reject(error);

    const detail = extractApiErrorDetail(error.response.data);
    if (detail) toast.error(detail);
    else if (status === 401) toast.error('API Key 无效，请检查配置');
    else if (status === 429) toast.error('请求频率超限，请稍后重试');
    else if (status >= 500) toast.error('服务器错误，请检查后端日志');
    return Promise.reject(error);
  },
);
