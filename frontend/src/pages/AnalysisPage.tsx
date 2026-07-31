// 研究分析（P2）：观点共识度量（Consensus 式）/ 研究空白检测（SciSpace 式）。
import { useCallback, useEffect, useRef, useState } from 'react';
import { BarChart3, Lightbulb, Loader2 } from 'lucide-react';

import { analysisApi } from '../api/client';
import { Button, Input, PageHeader, PageShell, SegmentedTabs } from '../components/ui';
import { toast } from '../stores/toastStore';
import type { AnalysisKind, AnalysisRun, ConsensusResult, GapResult, Stance } from '../types';
import { C } from '../theme/colors';
import { S } from '../theme/tokens';

const STANCE: Record<Stance, { label: string; color: string }> = {
  support: { label: '支持', color: '#10b981' },
  oppose: { label: '反对', color: '#ef4444' },
  neutral: { label: '中立', color: '#a3a3a3' },
  unclear: { label: '未明确', color: '#525252' },
};

export function AnalysisPage() {
  const [kind, setKind] = useState<AnalysisKind>('consensus');
  const [query, setQuery] = useState('');
  const [run, setRun] = useState<AnalysisRun | null>(null);
  const [busy, setBusy] = useState(false);
  const pollRef = useRef<number | null>(null);

  const stop = () => { if (pollRef.current) window.clearTimeout(pollRef.current); pollRef.current = null; };
  useEffect(() => () => stop(), []);

  const poll = useCallback((id: string) => {
    const tick = async () => {
      try {
        const r = await analysisApi.get(id);
        setRun(r);
        if (r.status === 'running' || r.status === 'pending') pollRef.current = window.setTimeout(tick, 3000);
        else setBusy(false);
      } catch { setBusy(false); }
    };
    void tick();
  }, []);

  const generate = async () => {
    if (kind === 'consensus' && !query.trim()) { toast.error('请输入一个研究问题'); return; }
    stop(); setBusy(true); setRun(null);
    try {
      const r = await analysisApi.create({ kind, query: query.trim() });
      setRun(r);
      poll(r.id);
    } catch (e) {
      setBusy(false);
      toast.error((e as { message?: string })?.message || '启动失败');
    }
  };

  const running = busy || run?.status === 'running' || run?.status === 'pending';

  return (
    <PageShell width="form">
      <PageHeader
        icon={<BarChart3 size={19} strokeWidth={2} />}
        title="研究分析"
        description="基于本地文献库做观点共识度量或研究空白检测。"
        toolbar={
          <SegmentedTabs
            value={kind}
            onChange={(k) => {
              setKind(k);
              setRun(null);
            }}
            items={[
              { key: 'consensus', label: '观点共识', icon: <BarChart3 size={14} /> },
              { key: 'gap', label: '研究空白', icon: <Lightbulb size={14} /> },
            ]}
          />
        }
      />

      {/* 输入行撑满内容宽度：原先输入框被固定成窄条，长研究问题看不全 */}
      <div style={{ display: 'flex', gap: S.sm, marginBottom: S.xl }}>
        <Input
          block
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !running) generate(); }}
          placeholder={kind === 'consensus' ? '研究问题，如：间歇性禁食能改善代谢健康吗？' : '可选：聚焦主题（留空则分析全库）'}
          style={{ flex: 1, padding: '10px 12px' }}
        />
        <Button
          variant="primary"
          size="lg"
          onClick={generate}
          busy={running}
          icon={running ? <Loader2 size={15} style={{ animation: 'spin 1s linear infinite' }} /> : null}
        >
          分析
        </Button>
      </div>

      {running && <div style={{ color: C.muted, fontSize: 13 }}>正在分析（约 20-40 秒）…</div>}
      {run?.status === 'failed' && <div style={{ color: C.errText, fontSize: 13 }}>分析失败：{run.error_message}</div>}
      {run?.status === 'done' && run.result && (
        kind === 'consensus'
          ? <ConsensusView r={run.result as ConsensusResult} />
          : <GapView r={run.result as GapResult} />
      )}
    </PageShell>
  );
}

function ConsensusView({ r }: { r: ConsensusResult }) {
  const m = r.meter;
  const total = m.support + m.oppose + m.neutral + m.unclear || 1;
  const seg: [Stance, number][] = [['support', m.support], ['neutral', m.neutral], ['oppose', m.oppose], ['unclear', m.unclear]];
  return (
    <div>
      <div style={{ fontSize: 14, color: C.text, lineHeight: 1.6, marginBottom: 14 }}>{r.summary}</div>
      {/* 共识条 */}
      <div style={{ display: 'flex', height: 16, borderRadius: 8, overflow: 'hidden', marginBottom: 8 }}>
        {seg.map(([s, n]) => n > 0 ? <div key={s} style={{ width: `${(n / total) * 100}%`, background: STANCE[s].color }} title={`${STANCE[s].label} ${n}`} /> : null)}
      </div>
      <div style={{ display: 'flex', gap: 14, fontSize: 12, color: C.muted, marginBottom: 18 }}>
        {seg.map(([s, n]) => <span key={s} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}><span style={{ width: 9, height: 9, borderRadius: 5, background: STANCE[s].color }} />{STANCE[s].label} {n}</span>)}
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {r.papers.map((p, i) => (
          <div key={i} style={{ border: `1px solid ${C.border}`, borderRadius: 10, padding: 12, background: C.card }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
              <span style={{ fontSize: 11, fontWeight: 600, color: STANCE[p.stance].color, border: `1px solid ${STANCE[p.stance].color}`, borderRadius: 6, padding: '1px 7px' }}>{STANCE[p.stance].label}</span>
              <span style={{ fontSize: 13, color: C.text, fontWeight: 500 }}>{p.title || p.paper_id}</span>
            </div>
            <div style={{ fontSize: 12.5, color: C.muted, lineHeight: 1.5 }}>{p.reason}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function GapView({ r }: { r: GapResult }) {
  return (
    <div>
      <div style={{ fontSize: 14, color: C.text, lineHeight: 1.6, marginBottom: 16 }}>{r.summary}</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        {r.gaps.map((g, i) => (
          <div key={i} style={{ border: `1px solid ${C.border}`, borderRadius: 10, padding: 14, background: C.card }}>
            <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', marginBottom: 6 }}>
              <span style={{ fontSize: 13, fontWeight: 700, color: '#fbbf24' }}>#{i + 1}</span>
              <span style={{ fontSize: 14, fontWeight: 600, color: C.text }}>{g.title}</span>
            </div>
            <div style={{ fontSize: 13, color: C.muted, lineHeight: 1.6 }}>{g.detail}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
