// AI 快捷指令：预填对话输入并跳转 /chat（主能力由 Agent 执行，非独立 API 页）。
import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { papersApi } from '../api/client';
import { useChatStore } from '../stores/chatStore';
import type { AgentMode, Paper } from '../types';
import { C } from '../theme/colors';

const CARD: React.CSSProperties = {
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 10,
  padding: 20,
};

const INPUT: React.CSSProperties = {
  width: '100%',
  padding: '12px 14px',
  borderRadius: 10,
  border: `1px solid ${C.border}`,
  background: C.panel,
  color: C.text,
  fontSize: 14,
  outline: 'none',
  marginBottom: 12,
  boxSizing: 'border-box',
};

const BTN_PRIMARY: React.CSSProperties = {
  background: C.accentBtn,
  color: C.accentBtnText,
  padding: '8px 20px',
  borderRadius: 8,
  border: 'none',
  cursor: 'pointer',
  fontWeight: 600,
  fontSize: 13,
};

export function ResearchPage() {
  const navigate = useNavigate();
  const setChatIntent = useChatStore((s) => s.setChatIntent);

  const [topic, setTopic] = useState('');
  const [focus, setFocus] = useState('');
  const [hypothesis, setHypothesis] = useState('');
  const [constraints, setConstraints] = useState('');
  const [readerPapers, setReaderPapers] = useState<Paper[]>([]);
  const [readerPaperId, setReaderPaperId] = useState('');
  const [readerLoading, setReaderLoading] = useState(false);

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

  const goChat = (message: string, mode: AgentMode = 'ask') => {
    setChatIntent(message, mode);
    navigate('/chat');
  };

  return (
    <div style={{ padding: 24, maxWidth: 720, margin: '0 auto', color: C.text }}>
      <h1 style={{ fontSize: 20, fontWeight: 700, marginBottom: 8 }}>AI 快捷指令</h1>
      <p style={{ color: C.muted, fontSize: 14, lineHeight: 1.6, marginBottom: 20 }}>
        研究分析、文献库总结、实验设计等能力已统一由<strong style={{ color: C.text }}> 对话 Agent </strong>
        执行。填写下方内容后点击按钮，将跳转到对话页并预填指令（你可修改后再发送）。
      </p>

      <section style={{ ...CARD, marginBottom: 16 }}>
        <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 10 }}>文献阅读（PDF）</div>
        <p style={{ margin: '0 0 12px', color: C.muted, fontSize: 13 }}>
          阅读与划词翻译仍在阅读器中进行；分析与总结请走对话。
        </p>
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          <select
            value={readerPaperId}
            onChange={(e) => setReaderPaperId(e.target.value)}
            disabled={readerLoading || readerPapers.length === 0}
            style={{ ...INPUT, marginBottom: 0, flex: '1 1 280px' }}
          >
            {readerPapers.length === 0 ? (
              <option value="">{readerLoading ? '加载中…' : '暂无可阅读 PDF'}</option>
            ) : (
              readerPapers.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.title || '(无标题)'}
                </option>
              ))
            )}
          </select>
          <button
            type="button"
            style={{ ...BTN_PRIMARY, opacity: readerPaperId ? 1 : 0.5 }}
            disabled={!readerPaperId}
            onClick={() => navigate(`/papers/${encodeURIComponent(readerPaperId)}/read`)}
          >
            打开阅读器
          </button>
        </div>
      </section>

      <section style={{ ...CARD, marginBottom: 16 }}>
        <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 10 }}>研究切入点</div>
        <input
          type="text"
          style={INPUT}
          placeholder="例：大语言模型在医疗诊断中的应用"
          value={topic}
          onChange={(e) => setTopic(e.target.value)}
        />
        <button
          type="button"
          style={BTN_PRIMARY}
          disabled={!topic.trim()}
          onClick={() =>
            goChat(
              `基于我的文献库，与「${topic.trim()}」相关的研究切入点有哪些？请结合已向量化文献给出具体建议。`,
            )
          }
        >
          在对话中分析切入点 →
        </button>
      </section>

      <section style={{ ...CARD, marginBottom: 16 }}>
        <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 10 }}>文献库概览</div>
        <input
          type="text"
          style={INPUT}
          placeholder="关注方向（可留空）"
          value={focus}
          onChange={(e) => setFocus(e.target.value)}
        />
        <button
          type="button"
          style={BTN_PRIMARY}
          onClick={() =>
            goChat(
              focus.trim()
                ? `请总结我的文献库，关注方向：${focus.trim()}。`
                : '请总结我的文献库：主要主题、方法趋势与可继续深入的方向。',
            )
          }
        >
          在对话中总结文献库 →
        </button>
      </section>

      <section style={{ ...CARD, marginBottom: 16 }}>
        <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 10 }}>实验方案设计</div>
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
          placeholder="约束条件（例：单卡 GPU、数据集规模有限）"
          value={constraints}
          onChange={(e) => setConstraints(e.target.value)}
        />
        <button
          type="button"
          style={BTN_PRIMARY}
          disabled={!hypothesis.trim()}
          onClick={() => {
            const h = hypothesis.trim();
            const c = constraints.trim();
            goChat(
              `研究假设：${h}。${c ? `约束：${c}。` : ''}请结合文献库（若已向量化）设计可执行的实验方案，包括数据、基线、指标与步骤。`,
              'plan',
            );
          }}
        >
          在对话中设计实验（Plan 模式）→
        </button>
      </section>

      <section style={{ ...CARD, background: C.panel }}>
        <div style={{ fontSize: 13, color: C.muted, lineHeight: 1.55 }}>
          外网检索、下载、向量化、图谱抽取等也可直接在{' '}
          <button
            type="button"
            style={{ background: 'none', border: 'none', color: C.accent, cursor: 'pointer', padding: 0, fontSize: 13 }}
            onClick={() => navigate('/chat')}
          >
            对话
          </button>{' '}
          中用自然语言描述，例如：「帮我搜 3 篇 RL 论文并下载分析」。
        </div>
      </section>
    </div>
  );
}
