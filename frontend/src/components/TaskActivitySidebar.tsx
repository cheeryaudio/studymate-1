// 全局侧栏：任务动态 + 待定文献轮询，与各主页面同步展示。
import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { tasksApi } from '../api/client';
import { usePapersStore } from '../stores/papersStore';
import { toast } from '../stores/toastStore';
import type { Paper, Task } from '../types';

const C = {
  card: '#242736',
  border: '#2d3148',
  text: '#e2e8f0',
  muted: '#94a3b8',
  placeholder: '#4a5568',
  accent: '#6366f1',
  ok: '#10b981',
  err: '#fca5a5',
};

const TASK_TYPE_LABEL: Record<Task['task_type'], string> = {
  search: '外网检索',
  download: 'PDF 下载',
  analyze: '相关性分析',
  preprocess: '预处理',
  vectorize: '向量化',
  graph: '知识图谱',
};

const btnPrimary: React.CSSProperties = {
  flex: 1,
  padding: '6px 8px',
  borderRadius: 6,
  border: 'none',
  background: C.accent,
  color: '#fff',
  cursor: 'pointer',
  fontSize: 12,
};

const btnGhost: React.CSSProperties = {
  flex: 1,
  padding: '6px 8px',
  borderRadius: 6,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 12,
};

const btnIcon: React.CSSProperties = {
  width: 22,
  height: 22,
  borderRadius: 6,
  border: `1px solid ${C.border}`,
  background: 'transparent',
  color: C.muted,
  cursor: 'pointer',
  fontSize: 16,
  lineHeight: '18px',
  padding: 0,
};

function formatBytes(bytes?: number | null): string {
  if (bytes == null || !Number.isFinite(bytes)) return '未知';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB'];
  let value = bytes / 1024;
  let unit = units[0];
  for (let i = 1; i < units.length && value >= 1024; i += 1) {
    value /= 1024;
    unit = units[i];
  }
  return `${value >= 10 ? value.toFixed(1) : value.toFixed(2)} ${unit}`;
}

function downloadProgress(task: Task) {
  if (task.task_type !== 'download') return null;
  const progress = task.output_data?.download;
  const downloaded = progress?.downloaded_bytes ?? (task.status === 'success' ? Number(task.output_data?.size_bytes) : 0);
  const total = progress?.total_bytes ?? (task.status === 'success' ? Number(task.output_data?.size_bytes) : null);
  const rawPercent =
    progress?.percent ?? (total && downloaded ? (downloaded / total) * 100 : task.status === 'success' ? 100 : null);
  const percent = rawPercent == null || !Number.isFinite(rawPercent) ? null : Math.min(100, Math.max(0, rawPercent));
  return { downloaded, total, percent };
}

function taskErrorMessage(task: Task): string | null {
  if (task.status !== 'failed') return null;
  const msg = task.error_message?.trim();
  if (!msg) return '任务失败，后端未返回详细原因。';
  if (task.task_type === 'download') {
    return msg.includes('无法找到任何可用的 PDF 链接')
      ? '下载失败：未找到可下载 PDF，可能是闭源文献或原文链接不开放。'
      : msg.includes('库内已存在')
        ? msg
        : `下载失败：${msg}`;
  }
  return msg;
}

export function TaskActivitySidebar() {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [deletingTaskIds, setDeletingTaskIds] = useState<Set<string>>(() => new Set());
  const [retryingTaskIds, setRetryingTaskIds] = useState<Set<string>>(() => new Set());
  const deletingTaskIdsRef = useRef<Set<string>>(new Set());
  const pendingPapers = usePapersStore((s) => s.pendingPapers);
  const loadPending = usePapersStore((s) => s.loadPendingPapers);
  const updatePaperStatus = usePapersStore((s) => s.updatePaperStatus);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const t = await tasksApi.getTasks({ limit: 12 });
        if (alive) setTasks(t.filter((task) => !deletingTaskIdsRef.current.has(task.id)));
      } catch {
        if (alive) setTasks([]);
      }
      try {
        await loadPending();
      } catch {
        /* ignore */
      }
    };
    void tick();
    const id = window.setInterval(() => void tick(), 3000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [loadPending]);

  const deleteTask = async (taskId: string) => {
    deletingTaskIdsRef.current.add(taskId);
    setDeletingTaskIds(new Set(deletingTaskIdsRef.current));
    setTasks((prev) => prev.filter((task) => task.id !== taskId));
    try {
      await tasksApi.deleteTask(taskId);
    } finally {
      deletingTaskIdsRef.current.delete(taskId);
      setDeletingTaskIds(new Set(deletingTaskIdsRef.current));
    }
  };

  const retryTask = async (taskId: string) => {
    setRetryingTaskIds((prev) => new Set(prev).add(taskId));
    try {
      await tasksApi.retryTask(taskId);
      toast.success('任务已重新排队');
    } catch {
      /* axios 拦截器已提示 */
    } finally {
      setRetryingTaskIds((prev) => {
        const next = new Set(prev);
        next.delete(taskId);
        return next;
      });
    }
  };

  const taskStatusLabel = (st: Task['status']) => {
    if (st === 'pending') return '等待中';
    if (st === 'running') return '运行中';
    if (st === 'success') return '成功';
    return '失败';
  };

  const statusColor = (st: Task['status']) => {
    if (st === 'success') return C.ok;
    if (st === 'failed') return C.err;
    if (st === 'running') return C.accent;
    return C.muted;
  };

  return (
    <div style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 16 }}>
      <style>{`
        @keyframes sm-progress { 0% { transform: translateX(-40%); } 100% { transform: translateX(120%); } }
      `}</style>
      <section>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <span style={{ fontSize: 12, color: C.muted }}>任务动态</span>
          <Link to="/settings" style={{ fontSize: 11, color: C.accent, textDecoration: 'none' }}>
            系统自检
          </Link>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {tasks.length === 0 ? (
            <div style={{ fontSize: 13, color: C.placeholder }}>暂无任务</div>
          ) : (
            tasks.map((t) => {
              const errorMessage = taskErrorMessage(t);
              const dl = downloadProgress(t);
              const typeLabel = TASK_TYPE_LABEL[t.task_type] ?? t.task_type;
              return (
                <div
                  key={t.id}
                  style={{
                    padding: 10,
                    borderRadius: 8,
                    background: C.card,
                    border: `1px solid ${C.border}`,
                    fontSize: 12,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'flex-start', gap: 8 }}>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ color: C.text, fontWeight: 600 }}>{typeLabel}</div>
                      {t.related_paper_id ? (
                        <Link
                          to={`/papers/${t.related_paper_id}/read`}
                          style={{ color: C.accent, fontSize: 11, textDecoration: 'none', display: 'block', marginTop: 2 }}
                          title={t.related_paper_id}
                        >
                          查看文献 →
                        </Link>
                      ) : null}
                    </div>
                    <span style={{ color: statusColor(t.status), whiteSpace: 'nowrap' }}>
                      {taskStatusLabel(t.status)}
                    </span>
                    {t.status === 'failed' ? (
                      <button
                        type="button"
                        aria-label="重试任务"
                        title="重试"
                        disabled={retryingTaskIds.has(t.id)}
                        style={{
                          ...btnIcon,
                          fontSize: 12,
                          opacity: retryingTaskIds.has(t.id) ? 0.5 : 1,
                        }}
                        onClick={() => void retryTask(t.id)}
                      >
                        ↻
                      </button>
                    ) : null}
                    <button
                      type="button"
                      aria-label="删除任务动态"
                      title="删除"
                      disabled={deletingTaskIds.has(t.id)}
                      style={{
                        ...btnIcon,
                        opacity: deletingTaskIds.has(t.id) ? 0.5 : 1,
                        cursor: deletingTaskIds.has(t.id) ? 'not-allowed' : 'pointer',
                      }}
                      onClick={() => void deleteTask(t.id)}
                    >
                      ×
                    </button>
                  </div>
                  {dl ? (
                    <div style={{ marginTop: 7 }}>
                      <div
                        style={{
                          height: 6,
                          borderRadius: 999,
                          background: '#1a1d27',
                          overflow: 'hidden',
                          border: `1px solid ${C.border}`,
                        }}
                      >
                        <div
                          style={{
                            height: '100%',
                            width: `${dl.percent ?? 5}%`,
                            minWidth: t.status === 'running' ? 10 : 0,
                            background: C.accent,
                            transition: 'width 0.2s ease',
                          }}
                        />
                      </div>
                      <div style={{ color: C.muted, marginTop: 5, display: 'flex', justifyContent: 'space-between' }}>
                        <span>{dl.percent == null ? '下载中' : `${dl.percent.toFixed(1)}%`}</span>
                        <span>
                          {formatBytes(dl.downloaded)}
                          {' / '}
                          {dl.total ? formatBytes(dl.total) : '总大小未知'}
                        </span>
                      </div>
                    </div>
                  ) : t.status === 'running' ? (
                    <div
                      style={{
                        marginTop: 6,
                        height: 3,
                        borderRadius: 2,
                        background: `linear-gradient(90deg, ${C.accent}, transparent)`,
                        animation: 'sm-progress 1.2s ease infinite',
                      }}
                    />
                  ) : null}
                  {errorMessage ? (
                    <div style={{ color: C.err, marginTop: 6, lineHeight: 1.4 }}>{errorMessage}</div>
                  ) : null}
                </div>
              );
            })
          )}
        </div>
      </section>

      <section>
        <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>待定文献</div>
        {pendingPapers.length === 0 ? (
          <div style={{ fontSize: 13, color: C.placeholder }}>暂无待定</div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {pendingPapers.map((p: Paper) => (
              <div
                key={p.id}
                style={{
                  padding: 10,
                  borderRadius: 8,
                  background: C.card,
                  border: `1px solid ${C.border}`,
                }}
              >
                <div
                  style={{
                    fontSize: 13,
                    color: C.text,
                    marginBottom: 6,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={p.title}
                >
                  {p.title || '(无标题)'}
                </div>
                <div style={{ fontSize: 11, color: C.muted, marginBottom: 8 }}>
                  评分: {p.relevance_score != null ? p.relevance_score.toFixed(2) : '—'}
                </div>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    style={btnPrimary}
                    onClick={() => void updatePaperStatus(p.id, 'preprocessing')}
                  >
                    确认
                  </button>
                  <button
                    type="button"
                    style={btnGhost}
                    onClick={() => void updatePaperStatus(p.id, 'rejected')}
                  >
                    拒绝
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section style={{ fontSize: 11, color: C.placeholder, lineHeight: 1.5 }}>
        显示最近 12 条任务，每 3s 刷新。失败任务可点 ↻ 重试；详见 docs/ACCEPTANCE.md。
      </section>
    </div>
  );
}
