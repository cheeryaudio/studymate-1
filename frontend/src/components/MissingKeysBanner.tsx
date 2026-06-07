// 全站「缺 API Key」横幅：挂在主内容区顶部，任意页面可见。
// 解决「未配置 key 时用户完全无感、对话/检索静默失败」的问题。
// 必需项（LLM/embed）缺失时红色醒目；仅可选项缺失时低调灰提示。可本地关闭（按会话记忆）。
import { useEffect, useState } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

import { configApi, type ProviderKeyWarning } from '../api/client';
import { C } from '../theme/colors';

const BRAND_RED = '#c80000';
const DISMISS_KEY = 'sm-missing-keys-dismissed';

export function MissingKeysBanner() {
  const navigate = useNavigate();
  const [missing, setMissing] = useState<ProviderKeyWarning[]>([]);
  const [dismissed, setDismissed] = useState(() => {
    try {
      return sessionStorage.getItem(DISMISS_KEY) === '1';
    } catch {
      return false;
    }
  });

  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const s = await configApi.getProviderStatus();
        if (alive) setMissing(s.missing ?? []);
      } catch {
        /* 状态拉取失败不打扰用户（横幅本就是辅助提醒） */
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  if (dismissed || missing.length === 0) return null;

  const hasRequired = missing.some((m) => m.required);
  // 缺必需项 = 核心功能不可用，红色；只缺可选项 = 灰色低调提示。
  const accent = hasRequired ? BRAND_RED : C.muted;

  return (
    <div
      role="alert"
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        gap: 10,
        margin: '12px 16px 0',
        padding: '10px 14px',
        borderRadius: 10,
        border: `1px solid ${accent}66`,
        background: hasRequired ? `${BRAND_RED}14` : 'rgba(255,255,255,0.03)',
        color: C.text,
      }}
    >
      <AlertTriangle size={16} color={accent} style={{ flexShrink: 0, marginTop: 2 }} />
      <div style={{ flex: 1, minWidth: 0, fontSize: 13, lineHeight: 1.5 }}>
        <strong style={{ color: accent }}>
          {hasRequired ? '尚未配置 API Key —— 部分核心功能无法使用' : 'API Key 提醒'}
        </strong>
        <ul style={{ margin: '4px 0 0', paddingLeft: 18, color: C.muted }}>
          {missing.map((m) => (
            <li key={m.id}>
              {m.detail}
              <span style={{ opacity: 0.7 }}>（{m.env}）</span>
            </li>
          ))}
        </ul>
        <button
          type="button"
          onClick={() => navigate('/settings')}
          style={{
            marginTop: 8,
            padding: '5px 12px',
            borderRadius: 8,
            border: `1px solid ${accent}`,
            background: hasRequired ? BRAND_RED : 'transparent',
            color: hasRequired ? '#ffffff' : C.text,
            cursor: 'pointer',
            fontSize: 12,
            fontWeight: 600,
          }}
        >
          前往设置配置
        </button>
      </div>
      <button
        type="button"
        aria-label="关闭提醒"
        title="本次会话内不再提示"
        onClick={() => {
          setDismissed(true);
          try {
            sessionStorage.setItem(DISMISS_KEY, '1');
          } catch {
            /* 隐私模式下 sessionStorage 可能不可用，忽略 */
          }
        }}
        style={{
          border: 'none',
          background: 'transparent',
          color: C.muted,
          cursor: 'pointer',
          padding: 2,
          flexShrink: 0,
        }}
      >
        <X size={15} />
      </button>
    </div>
  );
}
