// 侧栏单条会话：单行标题 + 悬停才出现的图标操作。
// 改动理由：操作按钮原本常显且占独立一行，每行 68px，十几条会话就把左栏铺满噪点；
// 现在收进标题行右侧、hover/选中时淡入，行高 34px。
import { useState, type CSSProperties } from 'react';
import { Pencil, Trash2 } from 'lucide-react';

import type { Conversation } from '../types';
import { C } from '../theme/colors';
import { R, T } from '../theme/tokens';
import { SlideOutOnDelete } from './SlideOutOnDelete';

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

const iconBtn = (disabled: boolean): CSSProperties => ({
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  width: 22,
  height: 22,
  padding: 0,
  borderRadius: R.sm,
  border: 'none',
  background: 'transparent',
  color: disabled ? C.placeholder : C.muted,
  cursor: disabled ? 'not-allowed' : 'pointer',
  transition: `background ${T.fast}, color ${T.fast}`,
});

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
  const [hover, setHover] = useState(false);
  const showActions = hover || isSelected;
  const pulseStyle: CSSProperties | undefined =
    readPulseDelayMs != null
      ? { animation: `sm-row-read-pulse 380ms ease-out ${readPulseDelayMs}ms both` }
      : undefined;

  return (
    <SlideOutOnDelete
      deleting={isDeleting}
      style={{
        marginBottom: 2,
        borderRadius: R.md,
        background: isSelected ? C.card : hover ? 'rgba(255,255,255,0.04)' : 'transparent',
        borderLeft: isSelected ? `3px solid ${C.accent}` : '3px solid transparent',
        transition: `background ${T.fast}`,
        ...(pulseStyle || {}),
      }}
    >
      <div
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        style={{ display: 'flex', alignItems: 'center', gap: 2, paddingRight: 4 }}
      >
        <button
          type="button"
          onClick={() => void onSelect(c.id)}
          title={c.title}
          style={{
            flex: 1,
            minWidth: 0,
            textAlign: 'left',
            padding: '8px 6px 8px 9px',
            border: 'none',
            cursor: 'pointer',
            background: 'transparent',
            color: isSelected ? C.text : C.textSecondary,
            fontSize: 13,
            fontWeight: isSelected ? 550 : 400,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {c.title}
        </button>
        <div
          style={{
            display: 'flex',
            gap: 1,
            flexShrink: 0,
            opacity: showActions ? 1 : 0,
            pointerEvents: showActions ? 'auto' : 'none',
            transition: `opacity ${T.fast}`,
          }}
        >
          <button
            type="button"
            aria-label="重命名会话"
            title="重命名"
            onClick={(e) => {
              e.stopPropagation();
              onRename(c);
            }}
            style={iconBtn(false)}
          >
            <Pencil size={13} strokeWidth={1.9} />
          </button>
          <button
            type="button"
            aria-label="删除会话"
            title={deleteDisabled ? '生成中，无法删除' : '删除'}
            disabled={deleteDisabled}
            onClick={(e) => {
              e.stopPropagation();
              onDelete(c);
            }}
            style={iconBtn(deleteDisabled)}
          >
            <Trash2 size={13} strokeWidth={1.9} />
          </button>
        </div>
      </div>
    </SlideOutOnDelete>
  );
}
