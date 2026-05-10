// 侧栏单条会话：标题一行 +「改名」「删除」文字按钮（避免依赖特殊符号字体）
import type { CSSProperties } from 'react';

import type { Conversation } from '../types';

const chrome = {
  text: '#e2e8f0',
  muted: '#94a3b8',
  accent: '#6366f1',
  panelActive: '#242736',
  border: '#2d3148',
  delete: '#f87171',
  deleteDisabled: '#575c6b',
} as const;

export interface ChatConversationRowProps {
  conversation: Conversation;
  isSelected: boolean;
  deleteDisabled: boolean;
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
  onSelect,
  onRename,
  onDelete,
}: ChatConversationRowProps) {
  return (
    <div
      style={{
        marginBottom: 6,
        borderRadius: 8,
        background: isSelected ? chrome.panelActive : 'transparent',
        borderLeft: isSelected ? `3px solid ${chrome.accent}` : '3px solid transparent',
        padding: '4px 6px 6px 8px',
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
            borderColor: deleteDisabled ? chrome.deleteDisabled : '#7f1d1d',
            cursor: deleteDisabled ? 'not-allowed' : 'pointer',
          }}
        >
          删除
        </button>
      </div>
    </div>
  );
}
