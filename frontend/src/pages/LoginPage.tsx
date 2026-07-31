import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { authApi } from '../api/client';
import { StudyMateLogo } from '../components/StudyMateLogo';
import { useAuthStore } from '../stores/authStore';
import { C } from '../theme/colors';

const inp: React.CSSProperties = {
  width: '100%',
  padding: '10px 12px',
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 8,
  color: C.text,
  fontSize: 14,
  boxSizing: 'border-box',
};

export function LoginPage() {
  const navigate = useNavigate();
  const setAuth = useAuthStore((s) => s.setAuth);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !username.trim() || !password) return;
    setBusy(true);
    try {
      const r = await authApi.login(username.trim(), password);
      setAuth(r.token, r.username);
      navigate('/chat', { replace: true });
    } catch {
      /* 拦截器已提示「账号或密码错误」 */
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: C.bg,
      }}
    >
      <form
        onSubmit={submit}
        style={{
          width: 320,
          display: 'flex',
          flexDirection: 'column',
          gap: 14,
          padding: 28,
          border: `1px solid ${C.border}`,
          borderRadius: 14,
          background: C.panel,
          boxShadow: '0 12px 40px rgba(0,0,0,0.35)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, justifyContent: 'center', marginBottom: 4 }}>
          <StudyMateLogo size={28} />
          <span style={{ fontSize: 18, fontWeight: 700, color: C.text, letterSpacing: "0.08em" }}>ATLAS</span>
        </div>
        <input
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          placeholder="用户名"
          autoFocus
          style={inp}
        />
        <input
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="密码"
          type="password"
          style={inp}
        />
        <button
          type="submit"
          disabled={busy}
          style={{
            padding: '10px 12px',
            borderRadius: 8,
            border: 'none',
            background: C.accentBtn,
            color: C.accentBtnText,
            fontSize: 14,
            fontWeight: 600,
            cursor: busy ? 'not-allowed' : 'pointer',
            opacity: busy ? 0.6 : 1,
          }}
        >
          {busy ? '登录中…' : '登录'}
        </button>
      </form>
    </div>
  );
}
