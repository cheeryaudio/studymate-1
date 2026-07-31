/**
 * 空状态：主从两栏页面右侧「还没选东西」时的占位。
 *
 * 此前各页直接写一行 `<div style={{color: muted, padding: 24}}>选一个 skill 编辑…</div>`，
 * 一句话贴在 800×800 空白区的左上角，看着像渲染失败而不是「等你选」。
 */
import React from 'react';

import { C } from '../../theme/colors';
import { F, S } from '../../theme/tokens';

export interface EmptyStateProps {
  icon?: React.ReactNode;
  title: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
  /** 撑满父容器并垂直居中（主从两栏的详情区）；false 时只做水平居中 */
  fill?: boolean;
  style?: React.CSSProperties;
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  fill = true,
  style,
}: EmptyStateProps) {
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        textAlign: 'center',
        gap: S.sm,
        padding: S.xxl,
        ...(fill ? { height: '100%', minHeight: 220 } : null),
        ...style,
      }}
    >
      {icon ? (
        <div style={{ color: C.placeholder, marginBottom: S.xs, display: 'flex' }}>{icon}</div>
      ) : null}
      <div style={{ fontSize: 14, fontWeight: 550, color: C.textSecondary }}>{title}</div>
      {description ? (
        <div style={{ fontSize: F.small, color: C.placeholder, lineHeight: 1.6, maxWidth: 380 }}>
          {description}
        </div>
      ) : null}
      {action ? <div style={{ marginTop: S.md }}>{action}</div> : null}
    </div>
  );
}
