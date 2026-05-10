// 全局 Toast 容器：右下角滑入。

import { useToastStore } from '../stores/toastStore';

const bg: Record<'success' | 'error' | 'info', string> = {
  success: '#10b981',
  error: '#ef4444',
  info: '#6366f1',
};

export function ToastContainer() {
  const items = useToastStore((s) => s.items);

  return (
    <>
      <style>{`
        @keyframes sm-toast-in {
          from { transform: translateX(100%); opacity: 0; }
          to { transform: translateX(0); opacity: 1; }
        }
      `}</style>
      <div
        style={{
          position: 'fixed',
          right: 16,
          bottom: 16,
          zIndex: 9999,
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
          maxWidth: 360,
          pointerEvents: 'none',
        }}
      >
        {items.map((t) => (
          <div
            key={t.id}
            role="status"
            style={{
              pointerEvents: 'auto',
              background: bg[t.type],
              color: '#fff',
              padding: '12px 20px',
              borderRadius: 'var(--radius, 10px)',
              boxShadow: '0 4px 12px rgba(0,0,0,0.3)',
              fontSize: 14,
              lineHeight: 1.45,
              animation: 'sm-toast-in 0.35s ease-out both',
            }}
          >
            {t.message}
          </div>
        ))}
      </div>
    </>
  );
}
