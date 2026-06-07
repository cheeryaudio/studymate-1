// 学习产物（P1-4 续）：思维导图 / 闪卡 / 测验。侧栏三按钮 → 生成(轮询) → 全屏 modal 渲染。
import { useCallback, useEffect, useRef, useState } from 'react';
import * as d3 from 'd3';
import { Brain, Layers, ListChecks, Loader2, X, RotateCcw } from 'lucide-react';

import { artifactApi } from '../api/client';
import { toast } from '../stores/toastStore';
import type { ArtifactKind, Flashcard, MindmapNode, PaperArtifact, QuizQuestion } from '../types';
import { C } from '../theme/colors';

const KINDS: { kind: ArtifactKind; label: string; Icon: typeof Brain }[] = [
  { kind: 'mindmap', label: '思维导图', Icon: Brain },
  { kind: 'flashcards', label: '闪卡', Icon: Layers },
  { kind: 'quiz', label: '测验', Icon: ListChecks },
];

export function StudyArtifacts({ paperId }: { paperId: string }) {
  const [openKind, setOpenKind] = useState<ArtifactKind | null>(null);
  const [artifact, setArtifact] = useState<PaperArtifact | null>(null);
  const [loading, setLoading] = useState(false);
  const pollRef = useRef<number | null>(null);

  const stop = () => {
    if (pollRef.current) window.clearTimeout(pollRef.current);
    pollRef.current = null;
  };

  const poll = useCallback((kind: ArtifactKind) => {
    const tick = async () => {
      try {
        const a = await artifactApi.get(paperId, kind);
        setArtifact(a);
        if (a && (a.status === 'running' || a.status === 'pending')) {
          pollRef.current = window.setTimeout(tick, 3000);
        } else {
          setLoading(false);
        }
      } catch {
        setLoading(false);
      }
    };
    void tick();
  }, [paperId]);

  const open = async (kind: ArtifactKind, force = false) => {
    stop();
    setOpenKind(kind);
    setArtifact(null);
    setLoading(true);
    try {
      const existing = force ? null : await artifactApi.get(paperId, kind);
      if (existing && existing.status === 'done' && existing.content) {
        setArtifact(existing);
        setLoading(false);
        return;
      }
      await artifactApi.create(paperId, kind, force);
      poll(kind);
    } catch (e) {
      setLoading(false);
      toast.error((e as { message?: string })?.message || '生成失败');
    }
  };

  useEffect(() => () => stop(), []);

  return (
    <div style={{ marginTop: 18, paddingTop: 14, borderTop: `1px solid ${C.border}` }}>
      <div style={{ fontSize: 13, fontWeight: 600, color: C.text, marginBottom: 10 }}>学习产物</div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        {KINDS.map(({ kind, label, Icon }) => (
          <button
            key={kind}
            onClick={() => open(kind)}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 6, padding: '7px 11px',
              borderRadius: 8, border: `1px solid ${C.border}`, background: C.card, color: C.text,
              fontSize: 12.5, cursor: 'pointer',
            }}
          >
            <Icon size={14} /> {label}
          </button>
        ))}
      </div>

      {openKind && (
        <Modal title={KINDS.find((k) => k.kind === openKind)!.label} onClose={() => { stop(); setOpenKind(null); }} onRegen={() => open(openKind, true)}>
          {loading || !artifact || artifact.status === 'running' || artifact.status === 'pending' ? (
            <Center><Loader2 size={20} style={{ animation: 'spin 1s linear infinite' }} /> &nbsp;正在生成…（约 30 秒）</Center>
          ) : artifact.status === 'failed' ? (
            <Center><div style={{ color: C.errText }}>生成失败：{artifact.error_message}</div></Center>
          ) : openKind === 'mindmap' ? (
            <Mindmap root={artifact.content as MindmapNode} />
          ) : openKind === 'flashcards' ? (
            <Flashcards cards={artifact.content as Flashcard[]} />
          ) : (
            <Quiz questions={artifact.content as QuizQuestion[]} />
          )}
        </Modal>
      )}
    </div>
  );
}

function Modal({ title, onClose, onRegen, children }: { title: string; onClose: () => void; onRegen: () => void; children: React.ReactNode }) {
  return (
    <div
      onClick={onClose}
      style={{ position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.7)', zIndex: 100, display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}
    >
      <div onClick={(e) => e.stopPropagation()} style={{ width: 'min(900px, 92vw)', height: 'min(640px, 88vh)', background: C.panel, border: `1px solid ${C.borderStrong}`, borderRadius: 14, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        <div style={{ display: 'flex', alignItems: 'center', padding: '12px 16px', borderBottom: `1px solid ${C.border}` }}>
          <div style={{ fontSize: 14, fontWeight: 600, color: C.text }}>{title}</div>
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
            <button onClick={onRegen} title="重新生成" style={iconBtn}><RotateCcw size={15} /></button>
            <button onClick={onClose} style={iconBtn}><X size={16} /></button>
          </div>
        </div>
        <div style={{ flex: 1, minHeight: 0, overflow: 'auto', position: 'relative' }}>{children}</div>
      </div>
    </div>
  );
}

function Mindmap({ root }: { root: MindmapNode }) {
  const ref = useRef<SVGSVGElement | null>(null);
  useEffect(() => {
    const svgEl = ref.current;
    if (!svgEl || !root) return;
    const svg = d3.select(svgEl);
    svg.selectAll('*').remove();
    const hierarchy = d3.hierarchy<MindmapNode>(root, (d) => d.children);
    const nodeCount = hierarchy.descendants().length;
    const height = Math.max(420, nodeCount * 26);
    const width = 820;
    svg.attr('width', width).attr('height', height);
    const g = svg.append('g').attr('transform', 'translate(120,20)');
    const layout = d3.tree<MindmapNode>().size([height - 40, width - 280]);
    layout(hierarchy);
    g.append('g').attr('fill', 'none').attr('stroke', C.borderStrong).attr('stroke-width', 1.2)
      .selectAll('path').data(hierarchy.links()).join('path')
      .attr('d', d3.linkHorizontal<d3.HierarchyPointLink<MindmapNode>, d3.HierarchyPointNode<MindmapNode>>()
        .x((d) => (d as unknown as d3.HierarchyPointNode<MindmapNode>).y)
        .y((d) => (d as unknown as d3.HierarchyPointNode<MindmapNode>).x) as never);
    const node = g.selectAll('g.n').data(hierarchy.descendants() as d3.HierarchyPointNode<MindmapNode>[]).join('g')
      .attr('class', 'n').attr('transform', (d) => `translate(${d.y},${d.x})`);
    node.append('circle').attr('r', (d) => (d.depth === 0 ? 6 : 4)).attr('fill', (d) => (d.depth === 0 ? '#fbbf24' : d.children ? '#6366f1' : '#10b981'));
    node.append('text').attr('dy', '0.32em').attr('x', (d) => (d.children ? -8 : 8))
      .attr('text-anchor', (d) => (d.children ? 'end' : 'start'))
      .attr('font-size', (d) => (d.depth === 0 ? 13 : 12)).attr('font-weight', (d) => (d.depth === 0 ? 700 : 400))
      .attr('fill', C.textSecondary).text((d) => d.data.title);
  }, [root]);
  return <div style={{ padding: 12 }}><svg ref={ref} /></div>;
}

function Flashcards({ cards }: { cards: Flashcard[] }) {
  const [i, setI] = useState(0);
  const [flip, setFlip] = useState(false);
  if (!cards.length) return <Center>无卡片</Center>;
  const card = cards[i];
  const go = (d: number) => { setI((p) => (p + d + cards.length) % cards.length); setFlip(false); };
  return (
    <div style={{ padding: 24, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 16, height: '100%' }}>
      <div style={{ fontSize: 12, color: C.muted }}>{i + 1} / {cards.length}</div>
      <div onClick={() => setFlip((f) => !f)} style={{ flex: 1, width: '100%', maxWidth: 620, display: 'flex', alignItems: 'center', justifyContent: 'center', textAlign: 'center', padding: 28, background: C.card, border: `1px solid ${C.border}`, borderRadius: 14, cursor: 'pointer', fontSize: flip ? 15 : 17, lineHeight: 1.6, color: flip ? C.textSecondary : C.text }}>
        <div>
          <div style={{ fontSize: 11, color: C.muted, marginBottom: 10 }}>{flip ? '答案' : '问题（点击翻面）'}</div>
          {flip ? card.back : card.front}
        </div>
      </div>
      <div style={{ display: 'flex', gap: 12 }}>
        <button onClick={() => go(-1)} style={navBtn}>上一张</button>
        <button onClick={() => setFlip((f) => !f)} style={navBtn}>翻面</button>
        <button onClick={() => go(1)} style={navBtn}>下一张</button>
      </div>
    </div>
  );
}

function Quiz({ questions }: { questions: QuizQuestion[] }) {
  const [i, setI] = useState(0);
  const [picked, setPicked] = useState<number | null>(null);
  if (!questions.length) return <Center>无题目</Center>;
  const q = questions[i];
  const answered = picked != null;
  return (
    <div style={{ padding: 24, maxWidth: 680, margin: '0 auto' }}>
      <div style={{ fontSize: 12, color: C.muted, marginBottom: 8 }}>第 {i + 1} / {questions.length} 题</div>
      <div style={{ fontSize: 15, fontWeight: 600, color: C.text, marginBottom: 16, lineHeight: 1.5 }}>{q.question}</div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {q.options.map((opt, idx) => {
          const correct = idx === q.answer;
          const bg = !answered ? C.card : correct ? 'rgba(16,185,129,0.18)' : idx === picked ? 'rgba(120,120,120,0.18)' : C.card;
          return (
            <button key={idx} disabled={answered} onClick={() => setPicked(idx)}
              style={{ textAlign: 'left', padding: '10px 14px', borderRadius: 10, border: `1px solid ${answered && correct ? '#10b981' : C.border}`, background: bg, color: C.text, fontSize: 13.5, cursor: answered ? 'default' : 'pointer' }}>
              {String.fromCharCode(65 + idx)}. {opt}
            </button>
          );
        })}
      </div>
      {answered && (
        <div style={{ marginTop: 14, fontSize: 13, color: C.textSecondary, lineHeight: 1.6 }}>
          <span style={{ color: picked === q.answer ? '#10b981' : C.errText, fontWeight: 600 }}>
            {picked === q.answer ? '✓ 回答正确' : '✗ 回答错误'}
          </span>
          {q.explanation ? <div style={{ marginTop: 6, color: C.muted }}>{q.explanation}</div> : null}
        </div>
      )}
      <div style={{ marginTop: 18, display: 'flex', justifyContent: 'space-between' }}>
        <button onClick={() => { setI((p) => Math.max(0, p - 1)); setPicked(null); }} disabled={i === 0} style={navBtn}>上一题</button>
        <button onClick={() => { setI((p) => Math.min(questions.length - 1, p + 1)); setPicked(null); }} disabled={i === questions.length - 1} style={navBtn}>下一题</button>
      </div>
    </div>
  );
}

function Center({ children }: { children: React.ReactNode }) {
  return <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', color: C.muted, fontSize: 13 }}>{children}</div>;
}

const iconBtn: React.CSSProperties = { background: 'transparent', border: 'none', color: C.muted, cursor: 'pointer', padding: 4, display: 'inline-flex' };
const navBtn: React.CSSProperties = { padding: '7px 14px', borderRadius: 8, border: `1px solid ${C.border}`, background: C.card, color: C.text, fontSize: 13, cursor: 'pointer' };
