// 应用级登录状态：token 存 localStorage，全站请求自动带上（见 api/client）。
import { create } from 'zustand';

import { apiUrl } from '../api/baseUrl';

const TOKEN_KEY = 'studymate.token';
const USER_KEY = 'studymate.username';
let pendingCookieLogout: Promise<void> | null = null;

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function waitForPendingCookieLogout(): Promise<void> {
  return pendingCookieLogout ?? Promise.resolve();
}

export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  // 去重为 single-flight；下一次登录必须等待旧 Set-Cookie 删除响应完成，避免旧 logout
  // 晚于新 login 返回、把新写入的 sm_auth cookie 再次清掉。
  if (!pendingCookieLogout) {
    try {
      pendingCookieLogout = fetch(apiUrl('/api/auth/logout'), {
        method: 'POST',
        credentials: 'include',
      })
        .then(() => undefined)
        .catch(() => undefined)
        .finally(() => {
          pendingCookieLogout = null;
        });
    } catch {
      pendingCookieLogout = null;
    }
  }
}

interface AuthState {
  token: string | null;
  username: string | null;
  setAuth: (token: string, username: string) => void;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  token: getToken(),
  username: localStorage.getItem(USER_KEY),
  setAuth: (token, username) => {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, username);
    set({ token, username });
  },
  logout: () => {
    clearAuth();
    set({ token: null, username: null });
  },
}));
