// 侧栏单条会话：标题一行 +「改名」「删除」文字按钮（避免依赖特殊符号字体）
import type { CSSProperties } from 'react';

import type { Conversation } from '../types';
import { C } from '../theme/colors';
import { SlideOutOnDelete } from './SlideOutOnDelete';

const chrome = {
  text: C.text,
  muted: C.muted,
  accent: C.accent,
  panelActive: C.card,
  border: C.border,
  delete: C.muted,
  deleteDisabled: C.placeholder,
} as const;

export interface ChatConversationRowProps {
  conversation: Conversation;
  isSelected: boolean;
  deleteDisabled: boolean;
  /** 父级触发删除后置 true，行内播向左滑出动画（350ms），动画结束后父级才真删 */
  isDeleting?: boolean;
  /** "全部已读"扫描动画的批次 key，每次触发递增，强制 row 重启 keyframe */
  readPulseKey?: number;
  /** 行内 pulse 动画延迟 ms；null 不触发 */
  readPulseDelayMs?: number | null;
  onSelect: (id: string) => void;
  onRename: (c: Conversation) => void;
  onDelete: (c: Conversation) => void;
}

const miniBtn: CSSProperties = {
  padding: '2px 8px',
  borderRadius: 4,
  border: `1px solid ${chrome.border}`,
  background: 'rgba(0,0,0,0.2)',
  color: chrome.muted,
  cursor: 'pointer',
  fontSize: 11,
  lineHeight: 1.4,
};

export function ChatConversationRow({
  conversation: c,
  isSelected,
  deleteDisabled,
  isDeleting = false,
  readPulseKey: _readPulseKey = 0,
  readPulseDelayMs = null,
  onSelect,
  onRename,
  onDelete,
}: ChatConversationRowProps) {
  const pulseStyle: CSSProperties | undefined =
    readPulseDelayMs != null
      ? {
          animation: `sm-row-read-pulse 380ms ease-out ${readPulseDelayMs}ms both`,
        }
      : undefined;
  return (
    <SlideOutOnDelete
      deleting={isDeleting}
      style={{
        marginBottom: 6,
        borderRadius: 8,
        background: isSelected ? chrome.panelActive : 'transparent',
        borderLeft: isSelected ? `3px solid ${chrome.accent}` : '3px solid transparent',
        padding: '4px 6px 6px 8px',
        ...(pulseStyle || {}),
      }}
    >
      <button
        type="button"
        onClick={() => void onSelect(c.id)}
        style={{
          width: '100%',
          textAlign: 'left',
          padding: '6px 4px',
          borderRadius: 6,
          border: 'none',
          cursor: 'pointer',
          background: 'transparent',
          color: chrome.text,
          fontSize: 13,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          display: 'block',
        }}
        title={c.title}
      >
        {c.title}
      </button>
      <div
        style={{
          display: 'flex',
          justifyContent: 'flex-end',
          gap: 6,
          marginTop: 2,
          paddingRight: 2,
        }}
      >
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onRename(c);
          }}
          style={miniBtn}
        >
          改名
        </button>
        <button
          type="button"
          disabled={deleteDisabled}
          onClick={(e) => {
            e.stopPropagation();
            onDelete(c);
          }}
          style={{
            ...miniBtn,
            color: deleteDisabled ? chrome.deleteDisabled : chrome.delete,
            borderColor: deleteDisabled ? chrome.deleteDisabled : C.borderStrong,
            cursor: deleteDisabled ? 'not-allowed' : 'pointer',
          }}
        >
          删除
        </button>
      </div>
    </SlideOutOnDelete>
  );
}
