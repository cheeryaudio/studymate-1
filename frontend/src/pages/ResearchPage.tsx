// 研究助手独立页：切入点 / 文献库概览 / 实验设计（SSE 流式）。
import React, { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { StreamOutput } from '../components/StreamOutput';
import { papersApi, researchApi } from '../api/client';
import type { Paper } from '../types';

type CardStream = {
  visible: boolean;
  content: string;
  streamingContent: string;
  isStreaming: boolean;
};

function emptyCard(): CardStream {
  return { visible: false, content: '', streamingContent: '', isStreaming: false };
}

function useAbortableStream() {
  const acRef = useRef<AbortController | null>(null);
  const abort = () => {
    acRef.current?.abort();
    acRef.current = null;
  };
  return { acRef, abort };
}

const BG_SECONDARY = '#1a1d27';
const BORDER = '#2d3148';
const RADIUS = 10;
const ACCENT = '#6366f1';

const VAR_WRAPPER = {
  padding: 24,
  maxWidth: 800,
  margin: '0 auto' as const,
  ['--bg-secondary' as string]: BG_SECONDARY,
  ['--border' as string]: BORDER,
  ['--radius' as string]: `${RADIUS}px`,
  ['--color-accent' as string]: ACCENT,
  ['--bg-primary' as string]: '#0f1117',
  ['--text-muted' as string]: '#94a3b8',
};

const CARD: React.CSSProperties = {
  background: 'var(--bg-secondary)',
  border: '1px solid var(--border)',
  borderRadius: 'var(--radius)',
  padding: 20,
};

const CARD_TITLE: React.CSSProperties = {
  fontSize: 16,
  fontWeight: 600,
  marginBottom: 12,
};

const INPUT: React.CSSProperties = {
  width: '100%',
  padding: '12px 14px',
  borderRadius: 'var(--radius)',
  border: '1px solid var(--border)',
  background: '#242736',
  color: '#e2e8f0',
  fontSize: 14,
  outline: 'none',
  marginBottom: 12,
};

const BTN_PRIMARY: React.CSSProperties = {
  background: 'var(--color-accent)',
  color: '#fff',
  padding: '8px 20px',
  borderRadius: 'var(--radius)',
  border: 'none',
  cursor: 'pointer',
  fontWeight: 600,
};

const BTN_GHOST: React.CSSProperties = {
  marginLeft: 8,
  padding: '8px 16px',
  borderRadius: 'var(--radius)',
  border: '1px solid var(--border)',
  background: 'transparent',
  color: '#94a3b8',
  cursor: 'pointer',
};

export function ResearchPage() {
  const navigate = useNavigate();
  const [topic, setTopic] = useState('');
  const [angles, setAngles] = useState<CardStream>(() => emptyCard());
  const [readerPapers, setReaderPapers] = useState<Paper[]>([]);
  const [readerPaperId, setReaderPaperId] = useState('');
  const [readerLoading, setReaderLoading] = useState(false);

  const [focus, setFocus] = useState('');
  const [lib, setLib] = useState<CardStream>(() => emptyCard());

  const [hypothesis, setHypothesis] = useState('');
  const [constraints, setConstraints] = useState('');
  const [exp, setExp] = useState<CardStream>(() => emptyCard());

  const a1 = useAbortableStream();
  const a2 = useAbortableStream();
  const a3 = useAbortableStream();

  const buf1 = useRef('');
  const buf2 = useRef('');
  const buf3 = useRef('');

  useEffect(() => {
    setReaderLoading(true);
    papersApi
      .getPapers({ page: 1, page_size: 100 })
      .then((res) => {
        const readable = res.items.filter((p) => !!(p.local_path && String(p.local_path).trim()));
        setReaderPapers(readable);
        setReaderPaperId((prev) => prev || readable[0]?.id || '');
      })
      .catch(() => {
        /* axios 拦截器已提示 */
      })
      .finally(() => setReaderLoading(false));
  }, []);

  const runAngles = () => {
    const t = topic.trim();
    if (!t || angles.isStreaming) return;
    a1.abort();
    buf1.current = '';
    setAngles({ visible: true, content: '', streamingContent: '', isStreaming: true });
    a1.acRef.current = researchApi.suggestAngles(
      t,
      (chunk) => {
        buf1.current += chunk;
        setAngles((prev) => ({ ...prev, streamingContent: buf1.current }));
      },
      () => {
        const full = buf1.current;
        setAngles({
          visible: true,
          content: full,
          streamingContent: '',
          isStreaming: false,
        });
        a1.acRef.current = null;
      },
      (msg) => {
        setAngles({
          visible: true,
          content: `错误：${msg}`,
          streamingContent: '',
          isStreaming: false,
        });
        a1.acRef.current = null;
      },
    );
  };

  const runLib = () => {
    if (lib.isStreaming) return;
    a2.abort();
    buf2.current = '';
    setLib({ visible: true, content: '', streamingContent: '', isStreaming: true });
    const f = focus.trim() || undefined;
    a2.acRef.current = researchApi.summarizeLibrary(
      f,
      (chunk) => {
        buf2.current += chunk;
        setLib((prev) => ({ ...prev, streamingContent: buf2.current }));
      },
      () => {
        const full = buf2.current;
        setLib({
          visible: true,
          content: full,
          streamingContent: '',
          isStreaming: false,
        });
        a2.acRef.current = null;
      },
      (msg) => {
        setLib({
          visible: true,
          content: `错误：${msg}`,
          streamingContent: '',
          isStreaming: false,
        });
        a2.acRef.current = null;
      },
    );
  };

  const runExp = () => {
    const h = hypothesis.trim();
    if (!h || exp.isStreaming) return;
    a3.abort();
    buf3.current = '';
    setExp({ visible: true, content: '', streamingContent: '', isStreaming: true });
    const c = constraints.trim() || undefined;
    a3.acRef.current = researchApi.designExperiment(
      h,
      c,
      (chunk) => {
        buf3.current += chunk;
        setExp((prev) => ({ ...prev, streamingContent: buf3.current }));
      },
      () => {
        const full = buf3.current;
        setExp({
          visible: true,
          content: full,
          streamingContent: '',
          isStreaming: false,
        });
        a3.acRef.current = null;
      },
      (msg) => {
        setExp({
          visible: true,
          content: `错误：${msg}`,
          streamingContent: '',
          isStreaming: false,
        });
        a3.acRef.current = null;
      },
    );
  };

  const canRegAngles = angles.visible && !angles.isStreaming && !!angles.content;
  const canRegLib = lib.visible && !lib.isStreaming && !!lib.content;
  const canRegExp = exp.visible && !exp.isStreaming && !!exp.content;

  return (
    <div style={VAR_WRAPPER as React.CSSProperties}>
      <h1 style={{ fontSize: 20, fontWeight: 700, marginBottom: 20, color: '#e2e8f0' }}>
        研究助手
      </h1>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        <section style={CARD}>
          <div style={CARD_TITLE}>文献阅读与翻译</div>
          <p style={{ margin: '0 0 12px', color: '#94a3b8', fontSize: 13, lineHeight: 1.6 }}>
            选择文献进入 PDF 原文阅读器，支持在原文上划词翻译和全文翻译保存。
          </p>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
            <select
              value={readerPaperId}
              onChange={(e) => setReaderPaperId(e.target.value)}
              disabled={readerLoading || readerPapers.length === 0}
              style={{
                ...INPUT,
                marginBottom: 0,
                flex: '1 1 320px',
                minWidth: 260,
              }}
            >
              {readerPapers.length === 0 ? (
                <option value="">{readerLoading ? '加载文献中...' : '暂无可阅读 PDF 文献'}</option>
              ) : (
                readerPapers.map((paper) => (
                  <option key={paper.id} value={paper.id}>
                    {paper.title || '(无标题)'}
                  </option>
                ))
              )}
            </select>
            <button
              type="button"
              style={{
                ...BTN_PRIMARY,
                opacity: readerPaperId ? 1 : 0.55,
                cursor: readerPaperId ? 'pointer' : 'not-allowed',
              }}
              disabled={!readerPaperId}
              onClick={() => navigate(`/papers/${encodeURIComponent(readerPaperId)}/read`)}
            >
              打开阅读器
            </button>
          </div>
        </section>

        <section style={CARD}>
          <div style={CARD_TITLE}>研究切入点建议</div>
          <input
            type="text"
            style={INPUT}
            placeholder="例：大语言模型在医疗诊断中的应用"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
          />
          <div>
            <button
              type="button"
              style={BTN_PRIMARY}
              disabled={angles.isStreaming}
              onClick={() => runAngles()}
            >
              生成切入点建议
            </button>
            {canRegAngles ? (
              <button type="button" style={BTN_GHOST} onClick={() => runAngles()}>
                重新生成
              </button>
            ) : null}
          </div>
          {angles.visible ? (
            <StreamOutput
              boxed
              content={angles.content}
              streamingContent={angles.streamingContent}
              isStreaming={angles.isStreaming}
              placeholder="点击上方按钮生成内容…"
              minHeight={160}
            />
          ) : null}
        </section>

        <section style={CARD}>
          <div style={CARD_TITLE}>文献库概览</div>
          <input
            type="text"
            style={INPUT}
            placeholder="关注方向（留空则概览全部）"
            value={focus}
            onChange={(e) => setFocus(e.target.value)}
          />
          <div>
            <button type="button" style={BTN_PRIMARY} disabled={lib.isStreaming} onClick={() => runLib()}>
              分析文献库
            </button>
            {canRegLib ? (
              <button type="button" style={BTN_GHOST} onClick={() => runLib()}>
                重新生成
              </button>
            ) : null}
          </div>
          {lib.visible ? (
            <StreamOutput
              boxed
              content={lib.content}
              streamingContent={lib.streamingContent}
              isStreaming={lib.isStreaming}
              placeholder="点击上方按钮生成内容…"
              minHeight={160}
            />
          ) : null}
        </section>

        <section style={CARD}>
          <div style={CARD_TITLE}>实验方案设计</div>
          <input
            type="text"
            style={INPUT}
            placeholder="研究假设"
            value={hypothesis}
            onChange={(e) => setHypothesis(e.target.value)}
          />
          <input
            type="text"
            style={INPUT}
            placeholder="约束条件（例：计算资源有限，只有单卡 GPU）"
            value={constraints}
            onChange={(e) => setConstraints(e.target.value)}
          />
          <div>
            <button type="button" style={BTN_PRIMARY} disabled={exp.isStreaming} onClick={() => runExp()}>
              设计实验方案
            </button>
            {canRegExp ? (
              <button type="button" style={BTN_GHOST} onClick={() => runExp()}>
                重新生成
              </button>
            ) : null}
          </div>
          {exp.visible ? (
            <StreamOutput
              boxed
              content={exp.content}
              streamingContent={exp.streamingContent}
              isStreaming={exp.isStreaming}
              placeholder="点击上方按钮生成内容…"
              minHeight={160}
            />
          ) : null}
        </section>
      </div>
    </div>
  );
}
