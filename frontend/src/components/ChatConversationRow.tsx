// 侧栏单条会话：选中、重命名、删除（与 Layout 配色一致）
import type { Conversation } from '../types';

const chrome = {
  text: '#e2e8f0',
  muted: '#94a3b8',
  accent: '#6366f1',
  panelActive: '#242736',
  delete: '#b45353',
  deleteDisabled: '#4a5568',
} as const;

export interface ChatConversationRowProps {
  conversation: Conversation;
  isSelected: boolean;
  deleteDisabled: boolean;
  onSelect: (id: string) => void;
  onRename: (c: Conversation) => void;
  onDelete: (c: Conversation) => void;
}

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
        display: 'flex',
        alignItems: 'center',
        gap: 4,
        marginBottom: 4,
        borderRadius: 8,
        background: isSelected ? chrome.panelActive : 'transparent',
        borderLeft: isSelected ? `3px solid ${chrome.accent}` : '3px solid transparent',
        paddingRight: 4,
      }}
    >
      <button
        type="button"
        onClick={() => void onSelect(c.id)}
        style={{
          flex: 1,
          minWidth: 0,
          textAlign: 'left',
          padding: '8px 6px 8px 10px',
          borderRadius: 6,
          border: 'none',
          cursor: 'pointer',
          background: 'transparent',
          color: chrome.text,
          fontSize: 13,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
        title={c.title}
      >
        {c.title}
      </button>
      <button
        type="button"
        aria-label="重命名"
        title="重命名"
        onClick={(e) => {
          e.stopPropagation();
          onRename(c);
        }}
        style={{
          flexShrink: 0,
          width: 28,
          height: 28,
          padding: 0,
          border: 'none',
          borderRadius: 6,
          background: 'transparent',
          color: chrome.muted,
          cursor: 'pointer',
          fontSize: 14,
        }}
      >
        ✎
      </button>
      <button
        type="button"
        aria-label="删除"
        title="删除"
        disabled={deleteDisabled}
        onClick={(e) => {
          e.stopPropagation();
          onDelete(c);
        }}
        style={{
          flexShrink: 0,
          width: 28,
          height: 28,
          padding: 0,
          border: 'none',
          borderRadius: 6,
          background: 'transparent',
          color: deleteDisabled ? chrome.deleteDisabled : chrome.delete,
          cursor: deleteDisabled ? 'not-allowed' : 'pointer',
          fontSize: 14,
        }}
      >
        🗑
      </button>
    </div>
  );
}
