// 小巧的主题标识 chip，复用在论文卡片、主题页等地方。
import type { CSSProperties, ReactNode } from 'react';

import { C } from '../theme/colors';

interface Props {
  color?: string;
  is_auto?: boolean;
  small?: boolean;
  onClick?: () => void;
  onRemove?: () => void;
  children: ReactNode;
}

export function TopicBadge({
  color,
  is_auto,
  small = false,
  onClick,
  onRemove,
  children,
}: Props) {
  const dot = `#${(color || '999999').replace(/^#/, '')}`;
  const base: CSSProperties = {
    display: 'inline-flex',
    alignItems: 'center',
    gap: 6,
    padding: small ? '2px 8px' : '4px 10px',
    borderRadius: 999,
    border: `1px solid ${C.border}`,
    background: C.card,
    color: C.text,
    fontSize: small ? 11 : 12,
    cursor: onClick ? 'pointer' : 'default',
    whiteSpace: 'nowrap',
  };
  return (
    <span style={base} onClick={onClick}>
      <span
        style={{
          width: 8,
          height: 8,
          borderRadius: 4,
          background: dot,
          flexShrink: 0,
        }}
      />
      <span style={{ lineHeight: 1.2 }}>{children}</span>
      {is_auto && (
        <span title="agent 自动创建" style={{ fontSize: 10, opacity: 0.7 }}>🤖</span>
      )}
      {onRemove && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onRemove();
          }}
          aria-label="移除主题"
          style={{
            marginLeft: 2,
            border: 'none',
            background: 'transparent',
            color: C.muted,
            cursor: 'pointer',
            padding: 0,
            fontSize: 13,
            lineHeight: 1,
          }}
        >
          ×
        </button>
      )}
    </span>
  );
}
