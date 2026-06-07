// 论文播客讲解面板（P1-4）：一键生成双人对话音频概览，轮询进度，播放 + 看脚本。
import { useCallback, useEffect, useRef, useState } from 'react';
import { Headphones, Loader2, Play, RefreshCw } from 'lucide-react';

import { podcastApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { Podcast } from '../types';
import { C } from '../theme/colors';

const btn: React.CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '8px 12px',
  borderRadius: 8,
  border: 'none',
  background: C.accentBtn,
  color: C.accentBtnText,
  fontSize: 13,
  fontWeight: 600,
  cursor: 'pointer',
};

export function PodcastPanel({ paperId }: { paperId: string }) {
  const [podcast, setPodcast] = useState<Podcast | null>(null);
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showScript, setShowScript] = useState(false);
  const pollRef = useRef<number | null>(null);
  const audioUrlRef = useRef<string | null>(null);

  const loadAudio = useCallback(async () => {
    try {
      const url = await podcastApi.audioObjectUrl(paperId);
      if (audioUrlRef.current) URL.revokeObjectURL(audioUrlRef.current);
      audioUrlRef.current = url;
      setAudioUrl(url);
    } catch {
      /* 音频拉取失败，保留文字脚本 */
    }
  }, [paperId]);

  const refresh = useCallback(async () => {
    const p = await podcastApi.get(paperId);
    setPodcast(p);
    if (p?.status === 'done' && p.has_audio && !audioUrlRef.current) void loadAudio();
    return p;
  }, [paperId, loadAudio]);

  useEffect(() => {
    void refresh();
    return () => {
      if (pollRef.current) window.clearTimeout(pollRef.current);
      if (audioUrlRef.current) URL.revokeObjectURL(audioUrlRef.current);
    };
  }, [refresh]);

  // running 时轮询
  useEffect(() => {
    if (podcast?.status !== 'running' && podcast?.status !== 'pending') return;
    let cancelled = false;
    const tick = async () => {
      const p = await refresh();
      if (cancelled) return;
      if (p && (p.status === 'running' || p.status === 'pending')) {
        pollRef.current = window.setTimeout(tick, 4000);
      }
    };
    pollRef.current = window.setTimeout(tick, 4000);
    return () => {
      cancelled = true;
      if (pollRef.current) window.clearTimeout(pollRef.current);
    };
  }, [podcast?.status, refresh]);

  const generate = async (force = false) => {
    setBusy(true);
    try {
      const p = await podcastApi.create(paperId, force);
      setPodcast(p);
      toast.success('开始生成播客（约 1-2 分钟）');
    } catch (e) {
      toast.error((e as { message?: string })?.message || '生成失败');
    } finally {
      setBusy(false);
    }
  };

  const status = podcast?.status;
  const running = status === 'running' || status === 'pending';

  return (
    <div style={{ marginTop: 18, paddingTop: 14, borderTop: `1px solid ${C.border}` }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <Headphones size={15} color={C.muted} />
        <span style={{ fontSize: 13, fontWeight: 600, color: C.text }}>播客讲解</span>
      </div>

      {!podcast || status === 'failed' ? (
        <>
          {status === 'failed' && (
            <div style={{ fontSize: 12, color: C.errText, marginBottom: 8 }}>
              生成失败：{podcast?.error_message}
            </div>
          )}
          <button style={{ ...btn, opacity: busy ? 0.6 : 1 }} disabled={busy} onClick={() => generate(true)}>
            {busy ? <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> : <Play size={14} />}
            {status === 'failed' ? ' 重新生成' : ' 生成双人讲解'}
          </button>
          <div style={{ fontSize: 11, color: C.muted, marginTop: 6 }}>
            基于本文正文生成两位主持人的对话音频（需已下载并预处理）。
          </div>
        </>
      ) : running ? (
        <div style={{ fontSize: 12, color: C.muted, display: 'flex', alignItems: 'center', gap: 8 }}>
          <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} />
          正在生成脚本与音频，约 1-2 分钟…
        </div>
      ) : (
        <>
          {audioUrl ? (
            <audio controls src={audioUrl} style={{ width: '100%', marginBottom: 8 }} />
          ) : (
            <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>音频加载中…</div>
          )}
          <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
            <button
              onClick={() => setShowScript((v) => !v)}
              style={{ border: 'none', background: 'transparent', color: C.muted, fontSize: 12, cursor: 'pointer', padding: 0 }}
            >
              {showScript ? '收起文字脚本' : '查看文字脚本'}
            </button>
            <button
              onClick={() => generate(true)}
              style={{ border: 'none', background: 'transparent', color: C.muted, fontSize: 12, cursor: 'pointer', padding: 0, display: 'inline-flex', alignItems: 'center', gap: 4 }}
              title="重新生成"
            >
              <RefreshCw size={12} /> 重新生成
            </button>
          </div>
          {showScript && (
            <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 8 }}>
              {podcast.script.map((t, i) => (
                <div key={i} style={{ fontSize: 12, lineHeight: 1.5 }}>
                  <span style={{ color: t.speaker === '研究员' ? '#10b981' : '#6366f1', fontWeight: 600 }}>
                    {t.speaker}：
                  </span>
                  <span style={{ color: C.textSecondary }}>{t.text}</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
