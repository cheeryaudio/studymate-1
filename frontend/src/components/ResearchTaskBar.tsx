// 对话页顶部的「研究任务」条：让这轮对话攒下来的东西看得见。
//
// 为什么加这个：生产数据里 84% 的会话只有一轮，用户问一句就走——因为对话本身
// 不留下任何东西。下载的论文散进全库，草稿留在看不见的工作区里，深加工功能
// （抽取表 / 共识分析 / 脑图）全在别的页面等着用户主动去找，于是使用量都是个位数。
// 这条栏把「这次对话 = 一个研究任务」显性化：攒了几篇、有没有草稿，一眼可见，
// 并给出直接进入任务详情的入口。
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { FileText, FolderOpen, Image as ImageIcon, Sparkles } from 'lucide-react';

import { chatApi } from '../api/client';
import { C } from '../theme/colors';
import type { ResearchTaskSummary } from '../types';

export interface ResearchTaskBarProps {
  conversationId: string;
  /** 消息数变化时重新拉取（下载完成后计数会变） */
  refreshKey?: number | string;
}

export function ResearchTaskBar({ conversationId, refreshKey }: ResearchTaskBarProps) {
  const navigate = useNavigate();
  const [task, setTask] = useState<ResearchTaskSummary | null>(null);
  const [promoting, setPromoting] = useState(false);

  useEffect(() => {
    let alive = true;
    if (!conversationId) {
      setTask(null);
      return;
    }
    chatApi
      .getConversationTask(conversationId)
      .then((t) => {
        if (alive) setTask(t);
      })
      .catch(() => {
        // 任务栏是增强信息，拿不到就当没有，不打扰用户
        if (alive) setTask(null);
      });
    return () => {
      alive = false;
    };
  }, [conversationId, refreshKey]);

  const promote = async () => {
    if (promoting) return;
    setPromoting(true);
    try {
      setTask(await chatApi.promoteConversationToTask(conversationId));
    } catch {
      /* 失败保持原状即可 */
    } finally {
      setPromoting(false);
    }
  };

  // 还没升格：给一个轻量入口，而不是空白。不主动为闲聊建任务。
  if (!task) {
    return (
      <div style={barStyle}>
        <span style={{ fontSize: 12, color: C.muted }}>
          这轮对话还没有存成研究任务
        </span>
        <button type="button" onClick={promote} disabled={promoting} style={linkBtn}>
          <Sparkles size={13} style={{ marginRight: 4, verticalAlign: -2 }} />
          {promoting ? '创建中…' : '存为研究任务'}
        </button>
      </div>
    );
  }

  return (
    <div style={barStyle}>
      <FolderOpen size={14} color={C.accent} style={{ flexShrink: 0 }} />
      <span
        style={{
          fontSize: 13,
          color: C.text,
          fontWeight: 500,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
          maxWidth: 260,
        }}
        title={task.name}
      >
        {task.name}
      </span>
      <Stat icon={<FileText size={12} />} n={task.paper_count} unit="篇文献" />
      {task.document_count > 0 ? (
        <Stat icon={<FileText size={12} />} n={task.document_count} unit="份草稿" />
      ) : null}
      {task.media_count > 0 ? (
        <Stat icon={<ImageIcon size={12} />} n={task.media_count} unit="个素材" />
      ) : null}
      <button
        type="button"
        onClick={() => navigate(`/research/${encodeURIComponent(task.id)}`)}
        style={{ ...linkBtn, marginLeft: 'auto' }}
      >
        打开任务 →
      </button>
    </div>
  );
}

function Stat({ icon, n, unit }: { icon: React.ReactNode; n: number; unit: string }) {
  return (
    <span
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 4,
        fontSize: 12,
        color: C.muted,
      }}
    >
      {icon}
      {n} {unit}
    </span>
  );
}

const barStyle: React.CSSProperties = {
  flexShrink: 0,
  display: 'flex',
  alignItems: 'center',
  gap: 12,
  padding: '7px 24px',
  borderBottom: `1px solid ${C.border}`,
  background: 'rgba(255,255,255,0.02)',
};

const linkBtn: React.CSSProperties = {
  border: 'none',
  background: 'transparent',
  color: C.accent,
  cursor: 'pointer',
  fontSize: 12,
  padding: 0,
};
