/** 统一卡片 + 卡片内区块标题。取代各页面自己写的 CARD/card 常量。 */
import React from 'react';

import { C } from '../../theme/colors';
import { F, R, S } from '../../theme/tokens';

export interface CardProps {
  /** 内边距档位：compact 用于列表行，normal 用于内容卡 */
  pad?: 'none' | 'compact' | 'normal';
  /** 卡片抬升一档背景，用于嵌套在卡片里的子块 */
  inset?: boolean;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const CARD_BASE: React.CSSProperties = {
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: R.xl,
  boxSizing: 'border-box',
};

export function Card({ pad = 'normal', inset = false, style, children }: CardProps) {
  return (
    <div
      style={{
        ...CARD_BASE,
        ...(inset ? { background: 'rgba(255,255,255,0.03)', borderRadius: R.lg } : null),
        padding: pad === 'none' ? 0 : pad === 'compact' ? `${S.md}px ${S.lg}px` : S.xl,
        ...style,
      }}
    >
      {children}
    </div>
  );
}

export interface CardHeaderProps {
  title: React.ReactNode;
  hint?: React.ReactNode;
  actions?: React.ReactNode;
  style?: React.CSSProperties;
}

export function CardHeader({ title, hint, actions, style }: CardHeaderProps) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-start',
        justifyContent: 'space-between',
        gap: S.md,
        marginBottom: hint ? S.md : S.lg,
        ...style,
      }}
    >
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: F.section, fontWeight: 600, color: C.text, letterSpacing: '-0.01em' }}>
          {title}
        </div>
        {hint ? (
          <div style={{ marginTop: S.xs, fontSize: F.small, color: C.muted, lineHeight: 1.5 }}>
            {hint}
          </div>
        ) : null}
      </div>
      {actions ? (
        <div style={{ display: 'flex', alignItems: 'center', gap: S.sm, flexShrink: 0 }}>
          {actions}
        </div>
      ) : null}
    </div>
  );
}
