// 统一状态徽章 / 评分胶囊 / 计数 chip。
import React from 'react';
import { C } from '../../theme/colors';

export type BadgeTone =
  | 'neutral' // 默认灰
  | 'success' // 完成 / ok
  | 'warn' // 进行中 / 等待
  | 'error' // 失败
  | 'info' // 强调（白色高亮）
  | 'accent'; // 评分 / 数值

export interface BadgeProps {
  tone?: BadgeTone;
  size?: 'sm' | 'md';
  pill?: boolean; // 圆胶囊；false = 标签矩形
  icon?: React.ReactNode;
  children?: React.ReactNode;
  title?: string;
  style?: React.CSSProperties;
}

const TONE: Record<BadgeTone, { bg: string; fg: string; border: string }> = {
  neutral: { bg: 'rgba(255,255,255,0.06)', fg: C.textSecondary, border: 'rgba(255,255,255,0.10)' },
  success: { bg: 'rgba(74,222,128,0.12)', fg: '#86efac', border: 'rgba(74,222,128,0.30)' },
  warn:    { bg: 'rgba(251,191,36,0.12)', fg: '#fde68a', border: 'rgba(251,191,36,0.30)' },
  error:   { bg: 'rgba(248,113,113,0.12)', fg: '#fca5a5', border: 'rgba(248,113,113,0.30)' },
  info:    { bg: 'rgba(255,255,255,0.10)', fg: C.text, border: 'rgba(255,255,255,0.22)' },
  accent:  { bg: 'rgba(165,180,252,0.12)', fg: '#c7d2fe', border: 'rgba(165,180,252,0.30)' },
};

export function Badge({
  tone = 'neutral',
  size = 'sm',
  pill = true,
  icon,
  children,
  title,
  style,
}: BadgeProps) {
  const t = TONE[tone];
  const padY = size === 'sm' ? 2 : 4;
  const padX = size === 'sm' ? 7 : 9;
  return (
    <span
      title={title}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        background: t.bg,
        color: t.fg,
        border: `1px solid ${t.border}`,
        borderRadius: pill ? 999 : 6,
        padding: `${padY}px ${padX}px`,
        fontSize: size === 'sm' ? 10.5 : 11.5,
        fontWeight: 500,
        lineHeight: 1.1,
        letterSpacing: '0.01em',
        whiteSpace: 'nowrap',
        verticalAlign: 'middle',
        ...style,
      }}
    >
      {icon ? (
        <span style={{ display: 'inline-flex', alignItems: 'center', lineHeight: 0 }}>{icon}</span>
      ) : null}
      {children}
    </span>
  );
}
