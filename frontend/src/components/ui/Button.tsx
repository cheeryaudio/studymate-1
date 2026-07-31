/** 统一按钮。此前每处按钮各写一份内联 style，尺寸/圆角/禁用态都不一致。 */
import React, { useState } from 'react';

import { C } from '../../theme/colors';
import { F, R, S, T } from '../../theme/tokens';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger';
export type ButtonSize = 'sm' | 'md' | 'lg';

export interface ButtonProps extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, 'style'> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  icon?: React.ReactNode;
  /** 忙碌态：禁用 + 降低不透明度，文案由调用方自己换 */
  busy?: boolean;
  block?: boolean;
  style?: React.CSSProperties;
}

const SIZES: Record<ButtonSize, { padding: string; fontSize: number; gap: number }> = {
  sm: { padding: '5px 10px', fontSize: F.micro, gap: 5 },
  md: { padding: '8px 12px', fontSize: F.body, gap: S.xs + 2 },
  lg: { padding: '10px 16px', fontSize: 14, gap: S.sm },
};

function palette(variant: ButtonVariant, hover: boolean) {
  switch (variant) {
    case 'primary':
      return {
        background: hover ? C.white : C.accentBtn,
        color: C.accentBtnText,
        border: '1px solid transparent',
        fontWeight: 600,
      };
    case 'danger':
      return {
        background: hover ? 'rgba(248,113,113,0.16)' : 'rgba(248,113,113,0.08)',
        color: '#fca5a5',
        border: '1px solid rgba(248,113,113,0.30)',
        fontWeight: 500,
      };
    case 'ghost':
      return {
        background: hover ? 'rgba(255,255,255,0.06)' : 'transparent',
        color: hover ? C.text : C.muted,
        border: '1px solid transparent',
        fontWeight: 500,
      };
    case 'secondary':
    default:
      return {
        background: hover ? 'rgba(255,255,255,0.06)' : C.card,
        color: C.text,
        border: `1px solid ${C.border}`,
        fontWeight: 500,
      };
  }
}

export function Button({
  variant = 'secondary',
  size = 'md',
  icon,
  busy = false,
  block = false,
  disabled,
  children,
  style,
  onMouseEnter,
  onMouseLeave,
  ...rest
}: ButtonProps) {
  const [hover, setHover] = useState(false);
  const off = Boolean(disabled) || busy;
  const s = SIZES[size];
  const p = palette(variant, hover && !off);
  return (
    <button
      type={rest.type ?? 'button'}
      disabled={off}
      onMouseEnter={(e) => {
        setHover(true);
        onMouseEnter?.(e);
      }}
      onMouseLeave={(e) => {
        setHover(false);
        onMouseLeave?.(e);
      }}
      style={{
        display: block ? 'flex' : 'inline-flex',
        width: block ? '100%' : undefined,
        alignItems: 'center',
        justifyContent: 'center',
        gap: s.gap,
        padding: s.padding,
        fontSize: s.fontSize,
        borderRadius: R.md,
        cursor: off ? 'not-allowed' : 'pointer',
        opacity: off ? 0.5 : 1,
        transition: `background ${T.fast}, color ${T.fast}, opacity ${T.fast}`,
        whiteSpace: 'nowrap',
        boxSizing: 'border-box',
        ...p,
        ...style,
      }}
      {...rest}
    >
      {icon}
      {children}
    </button>
  );
}
