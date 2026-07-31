/**
 * 页面骨架：所有路由页的唯一容器。
 *
 * 之前每页各写一套 padding/maxWidth/居中，同一层级的模块在不同页面位置对不齐
 * （抽取表和研究分析被挤成窄柱、左侧留出大片空白；文献库却是通栏）。
 * 现在宽度只能从 tokens 的三档里选，水平内边距全站一致。
 */
import React from 'react';

import { C } from '../../theme/colors';
import { F, S, WIDTH, type PageWidth } from '../../theme/tokens';

export interface PageShellProps {
  /** 内容宽度档位，见 tokens.WIDTH */
  width?: PageWidth;
  /**
   * true = 页面自己撑满视口高度并在内部滚动（主从两栏、表格、图谱）；
   * false = 内容按自然高度流动，由 Layout 的 main 滚动（表单、结果流）。
   */
  fill?: boolean;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export function PageShell({ width = 'normal', fill = false, style, children }: PageShellProps) {
  const maxWidth = WIDTH[width];
  return (
    <div
      style={{
        // 右侧留出 44px：Layout 收起态的侧栏把手贴在右边缘，否则会压住搜索框等控件
        padding: `${S.xl}px 44px ${S.xl}px ${S.xl}px`,
        width: '100%',
        boxSizing: 'border-box',
        ...(maxWidth ? { maxWidth: maxWidth + 44 + S.xl, margin: '0 auto' } : null),
        ...(fill
          ? { height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }
          : null),
        color: C.text,
        ...style,
      }}
    >
      {children}
    </div>
  );
}

export interface PageHeaderProps {
  title: string;
  description?: React.ReactNode;
  icon?: React.ReactNode;
  /** 右上角操作区（新建 / 导入 等主行为） */
  actions?: React.ReactNode;
  /** 标题下方的一整行控件（筛选、搜索、分段控件） */
  toolbar?: React.ReactNode;
}

export function PageHeader({ title, description, icon, actions, toolbar }: PageHeaderProps) {
  return (
    <header style={{ flexShrink: 0, marginBottom: S.lg }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: S.lg,
        }}
      >
        <div style={{ minWidth: 0 }}>
          <h1
            style={{
              margin: 0,
              display: 'flex',
              alignItems: 'center',
              gap: S.sm,
              fontSize: F.title,
              fontWeight: 650,
              letterSpacing: '-0.015em',
              color: C.text,
            }}
          >
            {icon}
            {title}
          </h1>
          {description ? (
            <p
              style={{
                margin: `${S.xs}px 0 0`,
                fontSize: F.small,
                lineHeight: 1.6,
                color: C.muted,
                maxWidth: 780,
              }}
            >
              {description}
            </p>
          ) : null}
        </div>
        {actions ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: S.sm, flexShrink: 0 }}>
            {actions}
          </div>
        ) : null}
      </div>
      {toolbar ? (
        <div
          style={{
            marginTop: S.lg,
            display: 'flex',
            alignItems: 'center',
            gap: S.sm,
            flexWrap: 'wrap',
          }}
        >
          {toolbar}
        </div>
      ) : null}
    </header>
  );
}
