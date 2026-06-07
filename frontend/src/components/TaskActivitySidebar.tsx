// 全局侧栏：任务动态 + 待定文献轮询，与各主页面同步展示。
import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { RefreshCcw, X as XIcon } from 'lucide-react';

import { tasksApi } from '../api/client';
import { usePapersStore } from '../stores/papersStore';
import { toast } from '../stores/toastStore';
import type { Paper, Task } from '../types';
import { C } from '../theme/colors';
import { useLayoutShell } from './Layout';
import { SlideOutOnDelete } from './SlideOutOnDelete';
import { Badge, type BadgeTone } from './ui/Badge';
import { Skeleton } from './ui/Skeleton';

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
  background: C.accentBtn,
  color: C.accentBtnText,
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
  const [animatingDeleteIds, setAnimatingDeleteIds] = useState<Set<string>>(() => new Set());
  const [retryingTaskIds, setRetryingTaskIds] = useState<Set<string>>(() => new Set());
  const deletingTaskIdsRef = useRef<Set<string>>(new Set());
  const pendingPapers = usePapersStore((s) => s.pendingPapers);
  const loadPending = usePapersStore((s) => s.loadPendingPapers);
  const updatePaperStatus = usePapersStore((s) => s.updatePaperStatus);

  // 自动展开：检测到新任务 ID（之前没见过的）→ 弹出右栏
  const { setRightCollapsed } = useLayoutShell();
  // 用 null 标记"首次拉取尚未完成"。首次拉到的快照不触发展开（避免页面刷新就弹）
  const seenTaskIdsRef = useRef<Set<string> | null>(null);
  const seenPendingPaperIdsRef = useRef<Set<string> | null>(null);
  // 挂载后 2.5s 内不触发自动展开 —— 让 store 初始 fetch 完成、避免"页面一加载就弹"
  const armedRef = useRef(false);
  useEffect(() => {
    const id = window.setTimeout(() => {
      armedRef.current = true;
    }, 2500);
    return () => window.clearTimeout(id);
  }, []);

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const t = await tasksApi.getTasks({ limit: 12 });
        if (alive) {
          const incoming = t.filter((task) => !deletingTaskIdsRef.current.has(task.id));
          setTasks(incoming);
          const ids = incoming.map((task) => task.id);
          if (seenTaskIdsRef.current === null) {
            seenTaskIdsRef.current = new Set(ids);
          } else if (armedRef.current) {
            const fresh = ids.filter((id) => !seenTaskIdsRef.current!.has(id));
            if (fresh.length > 0) setRightCollapsed(false);
          }
          ids.forEach((id) => seenTaskIdsRef.current!.add(id));
        }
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
  }, [loadPending, setRightCollapsed]);

  // pendingPapers 是 store 状态：新待定文献到来时也展开（用户需要在右栏点确认/拒绝）
  useEffect(() => {
    const ids = pendingPapers.map((p) => p.id);
    if (seenPendingPaperIdsRef.current === null) {
      seenPendingPaperIdsRef.current = new Set(ids);
    } else if (armedRef.current) {
      const fresh = ids.filter((id) => !seenPendingPaperIdsRef.current!.has(id));
      if (fresh.length > 0) setRightCollapsed(false);
    }
    ids.forEach((id) => seenPendingPaperIdsRef.current!.add(id));
  }, [pendingPapers, setRightCollapsed]);

  const deleteTask = (taskId: string) => {
    // 标记动画中：行内播红箭头领头 + 向左滑出 350ms
    setAnimatingDeleteIds((prev) => {
      const next = new Set(prev);
      next.add(taskId);
      return next;
    });
    // 同时立刻打掉按钮 disable，避免重复触发
    deletingTaskIdsRef.current.add(taskId);
    setDeletingTaskIds(new Set(deletingTaskIdsRef.current));
    window.setTimeout(() => {
      void (async () => {
        setTasks((prev) => prev.filter((task) => task.id !== taskId));
        try {
          await tasksApi.deleteTask(taskId);
        } finally {
          deletingTaskIdsRef.current.delete(taskId);
          setDeletingTaskIds(new Set(deletingTaskIdsRef.current));
          setAnimatingDeleteIds((prev) => {
            if (!prev.has(taskId)) return prev;
            const next = new Set(prev);
            next.delete(taskId);
            return next;
          });
        }
      })();
    }, 350);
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
    if (st === 'retrying') return '重试中';
    if (st === 'success') return '完成';
    return '失败';
  };

  const taskStatusTone = (st: Task['status']): BadgeTone => {
    if (st === 'success') return 'success';
    if (st === 'failed') return 'error';
    if (st === 'running') return 'info';
    if (st === 'retrying') return 'warn';
    return 'warn';
  };

  // 「重试中」的简要说明：第几次 + 下次重试倒计时（让用户看到在退避而非卡死）
  const retryDetail = (t: Task): string | null => {
    if (t.status !== 'retrying') return null;
    const n = t.retry_count ?? 0;
    let when = '';
    if (t.next_retry_at) {
      const secs = Math.round((new Date(t.next_retry_at).getTime() - Date.now()) / 1000);
      if (secs > 0) when = `，约 ${secs}s 后重试`;
    }
    return `第 ${n} 次重试${when}（外部服务限流/超时，正在自动退避）`;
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
            seenTaskIdsRef.current === null ? (
              <>
                <Skeleton h={56} />
                <Skeleton h={56} w="92%" />
              </>
            ) : (
              <div style={{ fontSize: 13, color: C.placeholder }}>暂无任务</div>
            )
          ) : (
            tasks.map((t) => {
              const errorMessage = taskErrorMessage(t);
              const dl = downloadProgress(t);
              const typeLabel = TASK_TYPE_LABEL[t.task_type] ?? t.task_type;
              return (
                <SlideOutOnDelete
                  key={t.id}
                  deleting={animatingDeleteIds.has(t.id)}
                >
                <div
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
                    <Badge tone={taskStatusTone(t.status)}>{taskStatusLabel(t.status)}</Badge>
                    {t.status === 'failed' ? (
                      <button
                        type="button"
                        aria-label="重试任务"
                        title="重试"
                        disabled={retryingTaskIds.has(t.id)}
                        style={{
                          ...btnIcon,
                          opacity: retryingTaskIds.has(t.id) ? 0.5 : 1,
                          display: 'inline-flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                        }}
                        onClick={() => void retryTask(t.id)}
                      >
                        <RefreshCcw size={12} />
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
                        display: 'inline-flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                      }}
                      onClick={() => deleteTask(t.id)}
                    >
                      <XIcon size={12} />
                    </button>
                  </div>
                  {dl ? (
                    <div style={{ marginTop: 7 }}>
                      <div
                        style={{
                          height: 6,
                          borderRadius: 999,
                          background: C.panel,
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
                  ) : t.status === 'running' || t.status === 'retrying' ? (
                    <div
                      style={{
                        marginTop: 6,
                        height: 3,
                        borderRadius: 2,
                        background: `linear-gradient(90deg, ${t.status === 'retrying' ? C.warn : C.accent}, transparent)`,
                        animation: 'sm-progress 1.2s ease infinite',
                      }}
                    />
                  ) : null}
                  {retryDetail(t) ? (
                    <div style={{ color: C.warn, marginTop: 6, lineHeight: 1.4 }}>{retryDetail(t)}</div>
                  ) : null}
                  {errorMessage ? (
                    <div style={{ color: C.err, marginTop: 6, lineHeight: 1.4 }}>{errorMessage}</div>
                  ) : null}
                  {(() => {
                    // 失败的下载任务：把文章 URL 暴露成"打开文章页"按钮 —— 给用户手动下载兜底
                    if (t.status !== 'failed' || t.task_type !== 'download') return null;
                    const articleUrl =
                      (t.output_data as Record<string, unknown> | null | undefined)?.article_url;
                    if (typeof articleUrl !== 'string' || !articleUrl) return null;
                    return (
                      <a
                        href={articleUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                          marginTop: 6,
                          fontSize: 11,
                          color: C.accent,
                          textDecoration: 'none',
                          padding: '3px 8px',
                          borderRadius: 6,
                          border: `1px solid ${C.border}`,
                          background: C.panel,
                        }}
                        title="出版方拦截了自动下载，可在浏览器手动打开并保存 PDF"
                      >
                        打开文章页 ↗
                      </a>
                    );
                  })()}
                </div>
                </SlideOutOnDelete>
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

      {/* 移除了"显示最近 12 条任务，每 3s 刷新…详见 docs/ACCEPTANCE.md" —— 内部说明，不展示。 */}
    </div>
  );
}
