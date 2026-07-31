// 多媒体工作台：图像生成 / 上传 / 分析 + 版本历史轴。
// 当多模态 provider 未配置时显式提示并提供"前往设置"按钮。
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';

import { getApiBaseUrl, mediaApi } from '../api/client';
import { SlideOutOnDelete } from './SlideOutOnDelete';
import { confirmDialog } from '../stores/dialogStore';
import { toast } from '../stores/toastStore';
import type { DockContext } from './WorkspaceChatDock';
import { C } from '../theme/colors';
import type {
  MediaAssetDetail,
  MediaAssetSummary,
  MediaVersion,
  MultimodalStatus,
} from '../types';

const CARD: React.CSSProperties = {
  background: C.card,
  border: `1px solid ${C.border}`,
  borderRadius: 10,
  padding: 16,
};

const BTN_PRIMARY: React.CSSProperties = {
  background: C.accentBtn,
  color: C.accentBtnText,
  padding: '7px 14px',
  borderRadius: 8,
  border: 'none',
  cursor: 'pointer',
  fontWeight: 600,
  fontSize: 12,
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

const SOURCE_LABEL: Record<string, string> = {
  generated: '生成',
  edited: '重生成',
  uploaded: '上传',
  analyzed: '分析',
};

interface MultimediaWorkspaceProps {
  workspaceId: string;
  onContextChange?: (ctx: DockContext) => void;
}

export function MultimediaWorkspace({ workspaceId, onContextChange }: MultimediaWorkspaceProps) {
  const navigate = useNavigate();
  const apiBase = useMemo(() => getApiBaseUrl(), []);
  const [status, setStatus] = useState<MultimodalStatus | null>(null);
  const [assets, setAssets] = useState<MediaAssetSummary[]>([]);
  const [activeAsset, setActiveAsset] = useState<MediaAssetDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [prompt, setPrompt] = useState('');
  const [generating, setGenerating] = useState(false);
  const [analyzePrompt, setAnalyzePrompt] = useState('');
  const [analyzing, setAnalyzing] = useState(false);
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [compareVersion, setCompareVersion] = useState<number | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [deletingAssetId, setDeletingAssetId] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const refresh = useCallback(async () => {
    const [s, list] = await Promise.all([
      mediaApi.status().catch(() => null),
      mediaApi.list(workspaceId).catch(() => [] as MediaAssetSummary[]),
    ]);
    setStatus(s);
    setAssets(list);
    return list;
  }, [workspaceId]);

  useEffect(() => {
    (async () => {
      setLoading(true);
      try {
        const list = await refresh();
        if (list.length > 0 && !activeAsset) {
          const detail = await mediaApi.get(list[0].id);
          setActiveAsset(detail);
          setSelectedVersion(detail.latest_version_index);
        }
      } finally {
        setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refresh]);

  const openAsset = async (id: string) => {
    const detail = await mediaApi.get(id);
    setActiveAsset(detail);
    setSelectedVersion(detail.latest_version_index);
  };

  // 推送当前多媒体上下文给共享 Allen 对话框
  useEffect(() => {
    if (!onContextChange) return;
    const v = activeAsset && selectedVersion != null
      ? activeAsset.versions.find((x) => x.version_index === selectedVersion)
      : undefined;
    const lines: string[] = [];
    lines.push(`[多媒体区上下文]`);
    lines.push(`- 工作区 ID: ${workspaceId}`);
    lines.push(`- 资产总数: ${assets.length}`);
    if (activeAsset) {
      lines.push(`- 当前资产 asset_id: ${activeAsset.id}`);
      lines.push(`- 当前资产标题: ${activeAsset.title || '(无标题)'}`);
      lines.push(`- 当前资产共 ${activeAsset.versions.length} 个版本`);
      if (v) {
        lines.push(`- 选中版本 v${v.version_index}: source=${v.source}, model=${v.model_id || '—'}`);
        if (v.prompt) lines.push(`- 该版本提示词: ${v.prompt.slice(0, 160)}`);
        if (v.analysis_text) {
          lines.push(`- 该版本已有分析: ${v.analysis_text.slice(0, 200).replace(/\n/g, ' ')}`);
        }
      }
    } else {
      lines.push(`- 当前未选中资产`);
    }
    lines.push(
      `多媒体当前没有专用工具供你直接生成/编辑图像，` +
      `用户要生成或分析时请提示他使用页面上的生成 / 分析按钮，` +
      `你可以帮他提炼更好的提示词或给出反馈。`,
    );
    onContextChange({
      preamble: lines.join('\n') + '\n',
      refresh: async () => {
        await refresh();
        if (activeAsset) {
          const fresh = await mediaApi.get(activeAsset.id);
          setActiveAsset(fresh);
        }
      },
      label: activeAsset
        ? `多媒体 · v${selectedVersion ?? '?'}`
        : `多媒体 · ${assets.length} 个资产`,
    });
  }, [activeAsset, selectedVersion, assets.length, workspaceId, onContextChange, refresh]);

  const onGenerate = async (asNewVersion: boolean) => {
    if (!prompt.trim()) {
      toast.error('请输入提示词');
      return;
    }
    setGenerating(true);
    try {
      const detail = await mediaApi.generate({
        workspace_id: workspaceId,
        prompt: prompt.trim(),
        asset_id: asNewVersion && activeAsset ? activeAsset.id : undefined,
      });
      setActiveAsset(detail);
      setSelectedVersion(detail.latest_version_index);
      setPrompt('');
      await refresh();
      toast.success(asNewVersion ? '已生成新版本' : '已生成图像');
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : '生成失败';
      if (/503/.test(msg)) {
        toast.error('多模态未配置，请前往设置');
      }
      /* 其他错误已由拦截器提示 */
    } finally {
      setGenerating(false);
    }
  };

  const onUpload = async (file: File) => {
    try {
      const detail = await mediaApi.upload(workspaceId, file, file.name);
      setActiveAsset(detail);
      setSelectedVersion(detail.latest_version_index);
      await refresh();
      toast.success('已上传');
    } catch {
      /* 拦截器已提示 */
    }
  };

  const onAnalyze = async () => {
    if (!activeAsset) return;
    if (!analyzePrompt.trim()) {
      toast.error('请输入分析问题');
      return;
    }
    setAnalyzing(true);
    try {
      const detail = await mediaApi.analyze({
        asset_id: activeAsset.id,
        prompt: analyzePrompt.trim(),
        version_index: selectedVersion ?? undefined,
      });
      setActiveAsset(detail);
      setSelectedVersion(detail.latest_version_index);
      setAnalyzePrompt('');
      toast.success('已生成分析');
    } catch {
      /* 拦截器已提示 */
    } finally {
      setAnalyzing(false);
    }
  };

  const onDeleteAsset = async () => {
    if (!activeAsset) return;
    const ok = await confirmDialog({
      title: '删除资产',
      message: '将删除该资产及其所有版本（含磁盘文件），不可恢复。',
      confirmText: '删除',
      danger: true,
    });
    if (!ok) return;
    const id = activeAsset.id;
    setDeletingAssetId(id);
    window.setTimeout(() => {
      void (async () => {
        try {
          await mediaApi.remove(id);
          setActiveAsset((cur) => (cur && cur.id === id ? null : cur));
          setSelectedVersion(null);
          await refresh();
          toast.success('已删除');
        } catch {
          /* 拦截器已提示 */
        } finally {
          setDeletingAssetId((cur) => (cur === id ? null : cur));
        }
      })();
    }, 350);
  };

  if (loading) {
    return <div style={{ ...CARD, padding: 32, color: C.muted }}>加载中…</div>;
  }

  const activeVersion: MediaVersion | undefined =
    activeAsset && selectedVersion != null
      ? activeAsset.versions.find((v) => v.version_index === selectedVersion)
      : undefined;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, height: '100%', minHeight: 0 }}>
      {/* 多模态状态条 */}
      {status && !status.ready && !status.llm_fallback_available ? (
        <div
          style={{
            ...CARD,
            borderColor: C.borderStrong,
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontSize: 13, fontWeight: 600 }}>多模态供应商未配置</div>
            <div style={{ fontSize: 12, color: C.muted, marginTop: 4 }}>
              图像生成与分析需要在设置中填写多模态 API Key 与模型 ID。可上传已有图像，但生成/分析功能将报错。
            </div>
          </div>
          <button type="button" style={BTN_PRIMARY} onClick={() => navigate('/settings')}>
            前往设置
          </button>
        </div>
      ) : status && status.using_fallback ? (
        <div
          style={{
            ...CARD,
            borderColor: C.borderStrong,
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 12,
          }}
        >
          <div>
            <div style={{ fontSize: 13, fontWeight: 600 }}>使用 LLM 回退（实验性）</div>
            <div style={{ fontSize: 12, color: C.muted, marginTop: 4 }}>
              未配置专用多模态 provider，系统会尝试用当前 LLM（{status.vision_model}）。
              若 LLM 不支持图像，生成/分析会失败并提示去配置多模态。建议在设置中填多模态 API Key。
            </div>
          </div>
          <button type="button" style={BTN_GHOST} onClick={() => navigate('/settings')}>
            前往设置
          </button>
        </div>
      ) : status ? (
        <div style={{ fontSize: 11, color: C.muted }}>
          多模态：<b style={{ color: C.text }}>{status.provider}</b> · 生成 {status.image_model} · 分析{' '}
          {status.vision_model}
        </div>
      ) : null}

      <div style={{ display: 'grid', gridTemplateColumns: '260px 1fr', gap: 16, flex: 1, minHeight: 0 }}>
        {/* 左：资产列表 */}
        <aside style={{ display: 'flex', flexDirection: 'column', gap: 10, minHeight: 0 }}>
          <div style={{ display: 'flex', gap: 6 }}>
            <input
              type="file"
              accept="image/*"
              ref={fileInputRef}
              style={{ display: 'none' }}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void onUpload(f);
                e.target.value = '';
              }}
            />
            <button
              type="button"
              style={{ ...BTN_PRIMARY, width: '100%' }}
              onClick={() => fileInputRef.current?.click()}
            >
              上传图像（点击选择文件）
            </button>
          </div>
          <div
            style={{
              ...CARD,
              padding: 8,
              flex: 1,
              minHeight: 0,
              overflowY: 'auto',
              borderColor: dragOver ? C.accent : C.border,
              background: dragOver ? C.panel : C.card,
              transition: 'background 0.15s, border-color 0.15s',
            }}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              const f = e.dataTransfer.files?.[0];
              if (f && f.type.startsWith('image/')) {
                void onUpload(f);
              } else if (f) {
                toast.error('请拖入图像文件');
              }
            }}
          >
            {assets.length === 0 ? (
              <div style={{ color: C.muted, fontSize: 12, padding: 8, textAlign: 'center' }}>
                还没有图像。<br />点上方按钮选择文件，或拖图像到此区域上传。
              </div>
            ) : (
              assets.map((a) => (
                <SlideOutOnDelete
                  key={a.id}
                  deleting={deletingAssetId === a.id}
                  style={{ marginBottom: 4 }}
                >
                <button
                  type="button"
                  onClick={() => void openAsset(a.id)}
                  style={{
                    display: 'block',
                    width: '100%',
                    textAlign: 'left',
                    background: activeAsset?.id === a.id ? C.panel : 'transparent',
                    border: `1px solid ${activeAsset?.id === a.id ? C.borderStrong : 'transparent'}`,
                    borderRadius: 6,
                    padding: '6px 8px',
                    color: C.text,
                    fontSize: 12,
                    cursor: 'pointer',
                  }}
                >
                  <div
                    style={{
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      fontWeight: 600,
                    }}
                    title={a.title}
                  >
                    {a.title || '(无标题)'}
                  </div>
                  <div style={{ color: C.muted, fontSize: 11, marginTop: 2 }}>
                    {a.version_count} 个版本
                  </div>
                </button>
                </SlideOutOnDelete>
              ))
            )}
          </div>
        </aside>

        {/* 右：详情 + 操作 */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14, minHeight: 0 }}>
          {/* 生成区 */}
          <section style={CARD}>
            <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
              {activeAsset ? '为当前资产生成新版本，或新建一张' : '生成新图像'}
            </div>
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="例：一幅展示自检索 LLM 工作流的概念示意图，简洁线条，深色背景"
              style={{ ...INPUT, minHeight: 70, resize: 'vertical', fontFamily: 'inherit' }}
            />
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 10 }}>
              <button
                type="button"
                style={{ ...BTN_GHOST, opacity: generating ? 0.6 : 1 }}
                onClick={() => void onGenerate(false)}
                disabled={generating}
              >
                {generating ? '生成中…' : '生成新资产'}
              </button>
              {activeAsset ? (
                <button
                  type="button"
                  style={{ ...BTN_PRIMARY, opacity: generating ? 0.6 : 1 }}
                  onClick={() => void onGenerate(true)}
                  disabled={generating}
                  title="在当前资产链上追加一个新版本"
                >
                  {generating ? '生成中…' : '+ 加为新版本'}
                </button>
              ) : null}
            </div>
          </section>

          {/* 详情区 */}
          {activeAsset ? (
            <div
              style={{
                ...CARD,
                flex: 1,
                minHeight: 0,
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'center' }}>
                <div style={{ minWidth: 0 }}>
                  <div
                    style={{
                      fontSize: 14,
                      fontWeight: 600,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                    title={activeAsset.title}
                  >
                    {activeAsset.title}
                  </div>
                  <div style={{ fontSize: 11, color: C.muted }}>
                    {activeAsset.version_count} 个版本 · 最新 v{activeAsset.latest_version_index}
                  </div>
                </div>
                <button
                  type="button"
                  style={{ ...BTN_GHOST, color: C.err }}
                  onClick={() => void onDeleteAsset()}
                >
                  删除资产
                </button>
              </div>

              {/* 版本时间轴：左键选中主版本；右键 / 长按 选定对比版本 */}
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ fontSize: 11, color: C.muted }}>
                  左键选当前版本，右键加入对比{compareVersion ? `（对比 v${compareVersion} ↔ v${selectedVersion}）` : ''}
                </div>
                {compareVersion ? (
                  <button
                    type="button"
                    style={{ ...BTN_GHOST, fontSize: 11, padding: '2px 8px' }}
                    onClick={() => setCompareVersion(null)}
                  >
                    退出对比
                  </button>
                ) : null}
              </div>
              <div
                style={{
                  display: 'flex',
                  gap: 8,
                  overflowX: 'auto',
                  padding: '4px 2px 8px',
                  borderBottom: `1px solid ${C.border}`,
                }}
              >
                {activeAsset.versions.map((v) => {
                  const isMain = selectedVersion === v.version_index;
                  const isCompare = compareVersion === v.version_index;
                  const borderColor = isMain
                    ? C.accent
                    : isCompare
                      ? '#fbbf24'
                      : 'transparent';
                  return (
                    <button
                      key={v.id}
                      type="button"
                      onClick={() => setSelectedVersion(v.version_index)}
                      onContextMenu={(e) => {
                        e.preventDefault();
                        if (v.version_index === selectedVersion) return;
                        setCompareVersion(
                          compareVersion === v.version_index ? null : v.version_index,
                        );
                      }}
                      style={{
                        border: `2px solid ${borderColor}`,
                        borderRadius: 6,
                        padding: 2,
                        background: C.panel,
                        cursor: 'pointer',
                      }}
                      title={`v${v.version_index} · ${SOURCE_LABEL[v.source] || v.source}（右键加入对比）`}
                    >
                      <img
                        src={`${apiBase}${v.file_url}`}
                        alt={`v${v.version_index}`}
                        style={{ display: 'block', width: 64, height: 64, objectFit: 'cover', borderRadius: 4 }}
                      />
                      <div
                        style={{
                          fontSize: 10,
                          color: isMain ? C.text : isCompare ? '#fbbf24' : C.muted,
                          textAlign: 'center',
                          marginTop: 2,
                        }}
                      >
                        v{v.version_index}
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* 当前版本预览 + 元数据；compareVersion 设置时左右对比 */}
              {compareVersion && activeAsset ? (
                <ComparisonView
                  apiBase={apiBase}
                  left={activeAsset.versions.find((v) => v.version_index === compareVersion)}
                  right={activeVersion}
                />
              ) : (
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, minHeight: 0 }}>
                  <div style={{ background: C.panel, borderRadius: 8, padding: 8, display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: 240 }}>
                    {activeVersion ? (
                      <img
                        src={`${apiBase}${activeVersion.file_url}`}
                        alt={`v${activeVersion.version_index}`}
                        style={{ maxWidth: '100%', maxHeight: 320, borderRadius: 6 }}
                      />
                    ) : (
                      <div style={{ color: C.muted }}>选择一个版本查看</div>
                    )}
                  </div>
                  <div style={{ fontSize: 12, color: C.muted, display: 'flex', flexDirection: 'column', gap: 6, minHeight: 0, overflow: 'auto' }}>
                    {activeVersion ? (
                      <>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <div>
                            <b style={{ color: C.text }}>v{activeVersion.version_index}</b>
                            {' · '}
                            {SOURCE_LABEL[activeVersion.source] || activeVersion.source}
                            {activeVersion.model_id ? `  ·  ${activeVersion.model_id}` : ''}
                          </div>
                          {activeVersion.prompt ? (
                            <button
                              type="button"
                              onClick={() => setPrompt(activeVersion.prompt)}
                              style={{ ...BTN_GHOST, fontSize: 11, padding: '2px 8px' }}
                              title="把这条提示词放回上方输入框，便于微调后再生成"
                            >
                              复用提示词
                            </button>
                          ) : null}
                        </div>
                        {activeVersion.prompt ? (
                          <div>
                            <div style={{ color: C.text, marginTop: 4 }}>提示词</div>
                            <div style={{ marginTop: 2 }}>{activeVersion.prompt}</div>
                          </div>
                        ) : null}
                        {activeVersion.analysis_text ? (
                          <div>
                            <div style={{ color: C.text, marginTop: 4 }}>分析结果</div>
                            <div style={{ marginTop: 2, whiteSpace: 'pre-wrap' }}>{activeVersion.analysis_text}</div>
                          </div>
                        ) : null}
                        <div style={{ color: C.muted, marginTop: 4 }}>
                          {activeVersion.created_at
                            ? new Date(activeVersion.created_at).toLocaleString('zh-CN')
                            : ''}
                        </div>
                      </>
                    ) : null}
                  </div>
                </div>
              )}

              {/* 分析输入 */}
              <div>
                <div style={{ fontSize: 12, color: C.muted, marginBottom: 6 }}>
                  问 Allen（基于当前选中版本）
                </div>
                <textarea
                  value={analyzePrompt}
                  onChange={(e) => setAnalyzePrompt(e.target.value)}
                  placeholder="例：图中有哪些主要元素？哪个最适合作为论文配图？"
                  style={{ ...INPUT, minHeight: 60, resize: 'vertical', fontFamily: 'inherit' }}
                />
                <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8 }}>
                  <button
                    type="button"
                    style={{ ...BTN_PRIMARY, opacity: analyzing ? 0.6 : 1 }}
                    onClick={() => void onAnalyze()}
                    disabled={analyzing}
                  >
                    {analyzing ? '分析中…' : '分析（生成新版本）'}
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div style={{ ...CARD, padding: 32, color: C.muted, textAlign: 'center' }}>
              选择左侧一个资产，或在上方输入提示词生成新图像。
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function ComparisonView(props: {
  apiBase: string;
  left?: MediaVersion;
  right?: MediaVersion;
}) {
  const { apiBase, left, right } = props;
  if (!left || !right) {
    return (
      <div style={{ background: C.panel, padding: 16, borderRadius: 8, color: C.muted }}>
        缺少对比版本
      </div>
    );
  }
  return (
    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, minHeight: 0 }}>
      {[left, right].map((v, idx) => (
        <div
          key={v.id}
          style={{
            background: C.panel,
            borderRadius: 8,
            padding: 10,
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            border: `1px solid ${idx === 0 ? '#fbbf24' : C.accent}`,
          }}
        >
          <div style={{ fontSize: 12, color: idx === 0 ? '#fbbf24' : C.text }}>
            v{v.version_index} · {v.source}
          </div>
          <div style={{ flex: 1, display: 'flex', justifyContent: 'center', alignItems: 'center' }}>
            <img
              src={`${apiBase}${v.file_url}`}
              alt={`v${v.version_index}`}
              style={{ maxWidth: '100%', maxHeight: 260, borderRadius: 6 }}
            />
          </div>
          {v.prompt ? (
            <div style={{ fontSize: 11, color: C.muted, maxHeight: 60, overflow: 'auto' }}>
              {v.prompt}
            </div>
          ) : null}
          {v.analysis_text ? (
            <div style={{ fontSize: 11, color: C.muted, maxHeight: 80, overflow: 'auto', whiteSpace: 'pre-wrap' }}>
              {v.analysis_text}
            </div>
          ) : null}
        </div>
      ))}
    </div>
  );
}
