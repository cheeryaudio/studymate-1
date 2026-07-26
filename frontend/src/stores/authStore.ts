// 应用级登录状态：token 存 localStorage，全站请求自动带上（见 api/client）。
import { create } from 'zustand';

const TOKEN_KEY = 'studymate.token';
const USER_KEY = 'studymate.username';

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  // 让后端清除 HttpOnly 鉴权 cookie（PDF/媒体 GET 用）。fire-and-forget，同源带 cookie。
  try {
    void fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' }).catch(() => {});
  } catch {
    /* 忽略：登出清 cookie 失败不应阻断前端登出 */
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
