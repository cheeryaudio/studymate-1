// 全局 Toast 容器：右下角玻璃质感栈式入场 + 倒计时进度条 + 类型图标。
import { CheckCircle2, AlertCircle, Info, X } from 'lucide-react';

import { useToastStore, type ToastEntry } from '../stores/toastStore';
import { C } from '../theme/colors';

const TOAST_DURATION_MS = 3000;

const TYPE_META: Record<
  ToastEntry['type'],
  { Icon: typeof CheckCircle2; iconColor: string; barColor: string }
> = {
  success: { Icon: CheckCircle2, iconColor: '#86efac', barColor: '#4ade80' },
  error:   { Icon: AlertCircle,  iconColor: '#fca5a5', barColor: '#f87171' },
  info:    { Icon: Info,         iconColor: '#c7d2fe', barColor: '#a5b4fc' },
};

export function ToastContainer() {
  const items = useToastStore((s) => s.items);
  const dismiss = useToastStore((s) => s.dismiss);

  return (
    <>
      <style>{`
        @keyframes sm-toast-in {
          from { transform: translateY(12px) scale(0.96); opacity: 0; }
          to   { transform: translateY(0) scale(1); opacity: 1; }
        }
        @keyframes sm-toast-bar {
          from { transform: scaleX(1); }
          to   { transform: scaleX(0); }
        }
      `}</style>
      <div
        style={{
          position: 'fixed',
          right: 20,
          bottom: 20,
          zIndex: 9999,
          display: 'flex',
          flexDirection: 'column-reverse',
          gap: 10,
          maxWidth: 380,
          pointerEvents: 'none',
        }}
      >
        {items.map((t) => {
          const { Icon, iconColor, barColor } = TYPE_META[t.type];
          return (
            <div
              key={t.id}
              role="status"
              style={{
                pointerEvents: 'auto',
                background: 'rgba(20, 20, 20, 0.78)',
                backdropFilter: 'blur(18px) saturate(160%)',
                WebkitBackdropFilter: 'blur(18px) saturate(160%)',
                color: C.text,
                border: '1px solid rgba(255, 255, 255, 0.08)',
                borderRadius: 12,
                padding: '12px 14px',
                paddingRight: 36,
                fontSize: 13,
                lineHeight: 1.45,
                boxShadow:
                  '0 18px 40px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.05)',
                animation: 'sm-toast-in 0.32s cubic-bezier(0.22, 1, 0.36, 1) both',
                position: 'relative',
                overflow: 'hidden',
                display: 'flex',
                alignItems: 'flex-start',
                gap: 10,
                minWidth: 240,
              }}
            >
              <Icon size={18} color={iconColor} style={{ flexShrink: 0, marginTop: 1 }} />
              <div style={{ flex: 1, wordBreak: 'break-word' }}>{t.message}</div>
              <button
                type="button"
                aria-label="关闭"
                onClick={() => dismiss(t.id)}
                style={{
                  position: 'absolute',
                  top: 8,
                  right: 8,
                  width: 20,
                  height: 20,
                  border: 'none',
                  background: 'transparent',
                  color: C.muted,
                  cursor: 'pointer',
                  borderRadius: 6,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  padding: 0,
                }}
              >
                <X size={14} />
              </button>
              {/* 倒计时进度条 */}
              <div
                style={{
                  position: 'absolute',
                  left: 0,
                  bottom: 0,
                  height: 2,
                  width: '100%',
                  background: barColor,
                  transformOrigin: 'left center',
                  opacity: 0.65,
                  animation: `sm-toast-bar ${TOAST_DURATION_MS}ms linear forwards`,
                }}
              />
            </div>
          );
        })}
      </div>
    </>
  );
}
