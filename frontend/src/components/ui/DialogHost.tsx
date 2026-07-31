/** 全局弹窗宿主：挂在 App 根上，消费 dialogStore 的排队请求。 */
import { useEffect, useRef, useState } from 'react';

import { useDialogStore } from '../../stores/dialogStore';
import { C } from '../../theme/colors';
import { EASE, F, R, S, T } from '../../theme/tokens';
import { Button } from './Button';
import { Input } from './Input';

export function DialogHost() {
  const pending = useDialogStore((s) => s.pending);
  const settle = useDialogStore((s) => s.settle);
  const [value, setValue] = useState('');
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const isPrompt = pending?.req.kind === 'prompt';

  useEffect(() => {
    if (!pending) return;
    setError(null);
    setValue(pending.req.kind === 'prompt' ? (pending.req.defaultValue ?? '') : '');
    // 等入场动画首帧后再聚焦并全选，方便直接改名
    const t = window.setTimeout(() => {
      inputRef.current?.focus();
      inputRef.current?.select();
    }, 40);
    return () => window.clearTimeout(t);
  }, [pending]);

  // Esc 关闭挂在 window 上：挂在弹窗根 div 的 onKeyDown 时，confirm 型弹窗
  // 没有任何元素持有焦点，keydown 落在 body 上永远传不到这里，Esc 会失灵。
  useEffect(() => {
    if (!pending) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      const { id, req } = pending;
      settle(id, req.kind === 'confirm' ? false : null);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [pending, settle]);

  if (!pending) return null;
  const { id, req } = pending;

  const cancel = () => settle(id, req.kind === 'confirm' ? false : null);
  const accept = () => {
    if (req.kind === 'confirm') {
      settle(id, true);
      return;
    }
    const v = value.trim();
    const msg = req.validate ? req.validate(v) : null;
    if (msg) {
      setError(msg);
      return;
    }
    settle(id, v);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={req.title}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) cancel();
      }}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1000,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'rgba(0,0,0,0.62)',
        backdropFilter: 'blur(6px)',
        WebkitBackdropFilter: 'blur(6px)',
        animation: `sm-dialog-fade ${T.fast} both`,
      }}
    >
      <style>{`
        @keyframes sm-dialog-fade { from { opacity: 0 } to { opacity: 1 } }
        @keyframes sm-dialog-rise {
          from { transform: translateY(10px) scale(0.98); opacity: 0 }
          to   { transform: none; opacity: 1 }
        }
      `}</style>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          accept();
        }}
        style={{
          width: 'min(420px, calc(100vw - 48px))',
          background: C.panel,
          border: `1px solid ${C.border}`,
          borderRadius: R.xl,
          boxShadow: '0 24px 64px rgba(0,0,0,0.55)',
          padding: S.xl,
          display: 'flex',
          flexDirection: 'column',
          gap: S.md,
          animation: `sm-dialog-rise 220ms ${EASE} both`,
        }}
      >
        <div style={{ fontSize: 15, fontWeight: 650, color: C.text, letterSpacing: '-0.01em' }}>
          {req.title}
        </div>
        {req.message ? (
          <div style={{ fontSize: F.body, lineHeight: 1.65, color: C.muted }}>{req.message}</div>
        ) : null}
        {isPrompt ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: S.xs + 2 }}>
            {req.kind === 'prompt' && req.label ? (
              <span style={{ fontSize: F.small, color: C.muted }}>{req.label}</span>
            ) : null}
            <Input
              ref={inputRef}
              block
              value={value}
              placeholder={req.kind === 'prompt' ? req.placeholder : undefined}
              onChange={(e) => {
                setValue(e.target.value);
                if (error) setError(null);
              }}
            />
            {error ? (
              <span style={{ fontSize: F.micro, color: '#fca5a5' }}>{error}</span>
            ) : null}
          </div>
        ) : null}
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: S.sm, marginTop: S.xs }}>
          <Button variant="ghost" onClick={cancel}>
            {req.cancelText ?? '取消'}
          </Button>
          <Button
            type="submit"
            variant={req.kind === 'confirm' && req.danger ? 'danger' : 'primary'}
          >
            {req.confirmText ?? '确定'}
          </Button>
        </div>
      </form>
    </div>
  );
}
