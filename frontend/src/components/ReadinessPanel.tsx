// 设置页：一键系统自检结果展示。
import React, { useState } from 'react';
import { configApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { ReadinessCheckItem } from '../types';

const C = {
  card: '#242736',
  border: '#2d3148',
  text: '#e2e8f0',
  muted: '#94a3b8',
  accent: '#6366f1',
  ok: '#10b981',
  err: '#ef4444',
};

export function ReadinessPanel() {
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState<boolean | null>(null);
  const [checks, setChecks] = useState<ReadinessCheckItem[]>([]);

  const run = async () => {
    setBusy(true);
    try {
      const r = await configApi.getReadiness();
      setReady(r.ready);
      setChecks(r.checks);
      if (r.ready) {
        toast.success('系统自检通过，可以开始文献工作流');
      } else {
        toast.error('部分必检项未通过，请查看下方详情');
      }
    } catch {
      setReady(false);
      setChecks([]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      style={{
        background: C.card,
        border: `1px solid ${C.border}`,
        borderRadius: 12,
        padding: 16,
        marginBottom: 20,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 16, color: C.text }}>系统自检</h2>
          <p style={{ margin: '6px 0 0', fontSize: 12, color: C.muted, lineHeight: 1.5 }}>
            检测数据库、Qdrant、LLM、Embedding 等；通过后再进行下载与 RAG。
          </p>
        </div>
        <button
          type="button"
          disabled={busy}
          onClick={() => void run()}
          style={{
            border: 'none',
            borderRadius: 8,
            padding: '8px 14px',
            background: busy ? C.border : C.accent,
            color: '#fff',
            cursor: busy ? 'not-allowed' : 'pointer',
            fontSize: 13,
            fontWeight: 600,
            whiteSpace: 'nowrap',
          }}
        >
          {busy ? '检测中…' : '一键系统自检'}
        </button>
      </div>

      {ready !== null ? (
        <div
          style={{
            marginTop: 12,
            padding: '8px 10px',
            borderRadius: 8,
            background: ready ? `${C.ok}18` : `${C.err}18`,
            border: `1px solid ${ready ? C.ok : C.err}55`,
            color: ready ? C.ok : C.err,
            fontSize: 13,
          }}
        >
          {ready ? '必检项均已通过' : '存在未通过的必检项'}
        </div>
      ) : null}

      {checks.length > 0 ? (
        <ul style={{ margin: '12px 0 0', padding: 0, listStyle: 'none', display: 'flex', flexDirection: 'column', gap: 8 }}>
          {checks.map((c) => (
            <li
              key={c.id}
              style={{
                padding: 10,
                borderRadius: 8,
                border: `1px solid ${C.border}`,
                background: '#1a1d27',
                fontSize: 12,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                <span style={{ color: C.text }}>
                  {c.label}
                  {c.required === false ? (
                    <span style={{ color: C.muted, marginLeft: 6 }}>（可选）</span>
                  ) : null}
                </span>
                <span style={{ color: c.ok ? C.ok : C.err, fontWeight: 600 }}>
                  {c.ok ? '通过' : '失败'}
                  {c.latency_ms != null ? ` · ${c.latency_ms}ms` : ''}
                </span>
              </div>
              {c.detail ? (
                <div style={{ color: C.muted, marginTop: 6, lineHeight: 1.45, wordBreak: 'break-word' }}>
                  {c.detail}
                </div>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}

      <p style={{ margin: '12px 0 0', fontSize: 11, color: C.muted }}>
        完整验收步骤见仓库根目录 <code style={{ color: C.text }}>docs/ACCEPTANCE.md</code>。
      </p>
    </section>
  );
}
