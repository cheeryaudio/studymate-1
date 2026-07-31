// 研究工作区列表：创建 / 进入 / 删除工作区。
import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Briefcase, Plus } from 'lucide-react';

import { workspacesApi } from '../api/client';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import { Button, PageHeader, PageShell } from '../components/ui';
import { C } from '../theme/colors';
import type { Workspace } from '../types';

const CARD: React.CSSProperties = {
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 10,
  padding: 16,
};

const INPUT: React.CSSProperties = {
  width: '100%',
  padding: '10px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  background: C.panel,
  color: C.text,
  fontSize: 13,
  outline: 'none',
  boxSizing: 'border-box',
};

const BTN_PRIMARY: React.CSSProperties = {
  background: C.accentBtn,
  color: C.accentBtnText,
  padding: '8px 18px',
  borderRadius: 8,
  border: 'none',
  cursor: 'pointer',
  fontWeight: 600,
  fontSize: 13,
};

const BTN_GHOST: React.CSSProperties = {
  background: 'transparent',
  color: C.muted,
  padding: '6px 12px',
  borderRadius: 8,
  border: `1px solid ${C.border}`,
  cursor: 'pointer',
  fontSize: 12,
};

export function ResearchPage() {
  const navigate = useNavigate();
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState('');
  const [question, setQuestion] = useState('');
  const [description, setDescription] = useState('');

  const refresh = async () => {
    setLoading(true);
    try {
      const list = await workspacesApi.list();
      setWorkspaces(list);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  const onCreate = async () => {
    const n = name.trim();
    if (!n) {
      toast.error('请填写工作区名称');
      return;
    }
    setCreating(true);
    try {
      const ws = await workspacesApi.create({
        name: n,
        description: description.trim(),
        research_question: question.trim(),
      });
      setName('');
      setQuestion('');
      setDescription('');
      setShowForm(false);
      toast.success('工作区已创建');
      navigate(`/research/${ws.id}`);
    } catch {
      /* axios 拦截器已提示 */
    } finally {
      setCreating(false);
    }
  };

  const onDelete = async (ws: Workspace) => {
    const ok = await confirmDialog({
      title: '删除工作区',
      message: `将删除「${ws.name}」。关联的论文与笔记不会被删除，但工作区结构会清空。`,
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    try {
      await workspacesApi.remove(ws.id);
      toast.success('已删除');
      await refresh();
    } catch {
      /* 拦截器已提示 */
    }
  };

  return (
    <PageShell width="form">
      <PageHeader
        icon={<Briefcase size={19} strokeWidth={2} />}
        title="研究工作区"
        description="一个工作区聚合一个研究任务的阅读、写作、实验设计与多媒体素材。"
        actions={
          <Button
            variant={showForm ? 'secondary' : 'primary'}
            icon={showForm ? undefined : <Plus size={14} />}
            onClick={() => setShowForm((v) => !v)}
          >
            {showForm ? '取消' : '新建工作区'}
          </Button>
        }
      />

      {showForm && (
        <section style={{ ...CARD, marginBottom: 20 }}>
          <div style={{ fontSize: 14, fontWeight: 600, marginBottom: 10 }}>新建工作区</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <input
              type="text"
              placeholder="工作区名称（必填，例如「自检索 LLM 研究」）"
              value={name}
              onChange={(e) => setName(e.target.value)}
              style={INPUT}
              autoFocus
            />
            <input
              type="text"
              placeholder="研究问题（一句话，可留空）"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              style={INPUT}
            />
            <textarea
              placeholder="备注（可留空）"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              style={{ ...INPUT, minHeight: 60, resize: 'vertical', fontFamily: 'inherit' }}
            />
            <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
              <button
                type="button"
                style={{ ...BTN_PRIMARY, opacity: creating ? 0.6 : 1 }}
                onClick={() => void onCreate()}
                disabled={creating}
              >
                {creating ? '创建中…' : '创建并进入'}
              </button>
            </div>
          </div>
        </section>
      )}

      {loading && workspaces.length === 0 ? (
        <div style={{ ...CARD, textAlign: 'center', color: C.muted }}>加载中…</div>
      ) : workspaces.length === 0 ? (
        <div style={{ ...CARD, textAlign: 'center', color: C.muted, padding: 32 }}>
          还没有研究工作区，点右上角"+ 新建工作区"开始第一个研究任务。
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {workspaces.map((ws) => (
            <div
              key={ws.id}
              style={{ ...CARD, cursor: 'pointer' }}
              onClick={() => navigate(`/research/${ws.id}`)}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 4 }}>{ws.name}</div>
                  {ws.research_question && (
                    <div style={{ fontSize: 12, color: C.muted, marginBottom: 6 }}>
                      问题：{ws.research_question}
                    </div>
                  )}
                  <div style={{ fontSize: 11, color: C.muted, display: 'flex', gap: 12 }}>
                    <span>{ws.paper_count} 篇论文</span>
                    <span>
                      更新于{' '}
                      {ws.updated_at ? new Date(ws.updated_at).toLocaleString('zh-CN') : '—'}
                    </span>
                  </div>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <button
                    type="button"
                    style={BTN_GHOST}
                    onClick={(e) => {
                      e.stopPropagation();
                      void onDelete(ws);
                    }}
                  >
                    删除
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </PageShell>
  );
}
