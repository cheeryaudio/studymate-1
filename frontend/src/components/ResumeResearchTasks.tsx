// 空对话首屏的「继续研究」区：把上次没做完的研究任务摆在最前面。
//
// 原本首屏是「你好，我是 Allen」+ 三个通用快捷提问，等于每次都从零开始——
// 这正是 84% 会话只有一轮的另一半原因：系统从不提醒用户「你上次在做什么」。
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, FileText, FolderOpen } from 'lucide-react';

import { workspacesApi } from '../api/client';
import { C } from '../theme/colors';
import type { Workspace } from '../types';

const MAX_SHOWN = 3;

export function ResumeResearchTasks() {
  const navigate = useNavigate();
  const [tasks, setTasks] = useState<Workspace[]>([]);

  useEffect(() => {
    let alive = true;
    workspacesApi
      .list()
      .then((list) => {
        if (!alive) return;
        // 后端已按 updated_at 倒序；这里只取前几条，避免首屏变成一个列表页
        setTasks((list || []).slice(0, MAX_SHOWN));
      })
      .catch(() => {
        if (alive) setTasks([]);
      });
    return () => {
      alive = false;
    };
  }, []);

  if (tasks.length === 0) return null;

  return (
    <div style={{ marginBottom: 28, textAlign: 'left' }}>
      <div
        style={{
          fontSize: 12,
          color: C.muted,
          marginBottom: 10,
          display: 'flex',
          alignItems: 'center',
          gap: 6,
        }}
      >
        <FolderOpen size={13} />
        继续上次的研究
      </div>
      <div style={{ display: 'grid', gap: 8 }}>
        {tasks.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => navigate(`/research/${encodeURIComponent(t.id)}`)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              padding: '12px 14px',
              borderRadius: 10,
              border: `1px solid ${C.border}`,
              background: C.panel,
              color: C.text,
              cursor: 'pointer',
              textAlign: 'left',
              fontSize: 13,
            }}
          >
            <span
              style={{
                flex: 1,
                minWidth: 0,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {t.name}
            </span>
            {typeof t.paper_count === 'number' && t.paper_count > 0 ? (
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  fontSize: 12,
                  color: C.muted,
                  flexShrink: 0,
                }}
              >
                <FileText size={12} />
                {t.paper_count}
              </span>
            ) : null}
            <ArrowRight size={14} color={C.muted} style={{ flexShrink: 0 }} />
          </button>
        ))}
      </div>
    </div>
  );
}
