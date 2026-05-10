// 对话页顶栏：当前会话标题与创建时间
import { formatConversationCreatedAt } from '../utils/formatDate';

const chrome = {
  text: '#e2e8f0',
  muted: '#94a3b8',
  panel: '#1a1d27',
  border: '#2d3148',
} as const;

export interface ChatConversationHeaderProps {
  title: string;
  createdAtIso: string;
}

export function ChatConversationHeader({ title, createdAtIso }: ChatConversationHeaderProps) {
  return (
    <div
      style={{
        flexShrink: 0,
        padding: '12px 24px',
        borderBottom: `1px solid ${chrome.border}`,
        background: chrome.panel,
      }}
    >
      <div style={{ fontWeight: 600, fontSize: 15, color: chrome.text, marginBottom: 4 }}>{title}</div>
      <div style={{ fontSize: 12, color: chrome.muted }}>
        创建于 {formatConversationCreatedAt(createdAtIso)}
      </div>
    </div>
  );
}
