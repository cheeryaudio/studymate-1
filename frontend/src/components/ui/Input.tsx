/** 统一输入框 / 多行输入。此前各页面自己写 inp/input 常量，宽度与占位色不一致。 */
import React from 'react';

import { C } from '../../theme/colors';
import { F, R, S, T } from '../../theme/tokens';

const base: React.CSSProperties = {
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: R.md,
  color: C.text,
  fontSize: F.body,
  padding: `${S.sm}px ${S.md}px`,
  boxSizing: 'border-box',
  outline: 'none',
  transition: `border-color ${T.fast}`,
  fontFamily: 'inherit',
};

export interface InputProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'style'> {
  /** true = 撑满父容器（搜索框等），默认由 style 控制 */
  block?: boolean;
  style?: React.CSSProperties;
}

export const Input = React.forwardRef<HTMLInputElement, InputProps>(function Input(
  { block = false, style, ...rest },
  ref,
) {
  return (
    <input ref={ref} {...rest} style={{ ...base, ...(block ? { width: '100%' } : null), ...style }} />
  );
});

export interface TextareaProps
  extends Omit<React.TextareaHTMLAttributes<HTMLTextAreaElement>, 'style'> {
  block?: boolean;
  style?: React.CSSProperties;
}

export function Textarea({ block = true, style, ...rest }: TextareaProps) {
  return (
    <textarea
      {...rest}
      style={{
        ...base,
        resize: 'vertical',
        lineHeight: 1.6,
        ...(block ? { width: '100%' } : null),
        ...style,
      }}
    />
  );
}

/** 表单行：左标签 + 右控件，标签宽度统一 */
export function Field({
  label,
  hint,
  children,
}: {
  label: React.ReactNode;
  hint?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: S.xs + 2 }}>
      <span style={{ fontSize: F.small, color: C.muted }}>{label}</span>
      {children}
      {hint ? <span style={{ fontSize: F.micro, color: C.placeholder }}>{hint}</span> : null}
    </label>
  );
}
