// 全局右下角「召回阅读器」浮动按钮：离开文章后可一键飞回上次在读的文献。
// 用 logo 同款红箭头；点击时一张「页面」从按钮处带着箭头飞出，再跳转。
//
// 收成圆形 FAB：带标题的长条（最宽 260px）常驻右下角，会压住对话输入框的发送键、
// 文献库分页条和右侧栏底部的任务卡。现在默认只有 40px 圆点，hover 才展开标题。
import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

import { useReaderStore } from '../stores/readerStore';
import { C } from '../theme/colors';
import { RedArrow } from './RedArrow';

const KEYFRAME_ID = 'reader-recall-keyframes';
const FLY_MS = 460;

// 注入一次飞出动画 keyframes
function ensureKeyframes() {
  if (document.getElementById(KEYFRAME_ID)) return;
  const el = document.createElement('style');
  el.id = KEYFRAME_ID;
  el.textContent = `
@keyframes reader-fly-out {
  0%   { transform: translate(0, 0) scale(0.18) rotate(6deg); opacity: 0; }
  35%  { opacity: 1; }
  100% { transform: translate(calc(-50vw + 50%), calc(-42vh + 50%)) scale(1) rotate(0deg); opacity: 1; }
}
@keyframes reader-arrow-nudge {
  0%, 100% { transform: translateX(0); }
  50%      { transform: translateX(-3px); }
}`;
  document.head.appendChild(el);
}

export function ReaderRecallButton() {
  const lastReader = useReaderStore((s) => s.lastReader);
  const navigate = useNavigate();
  const location = useLocation();
  const [flying, setFlying] = useState(false);
  const [hover, setHover] = useState(false);

  useEffect(() => {
    ensureKeyframes();
  }, []);

  if (!lastReader) return null;
  const readerPath = `/papers/${lastReader.paperId}/read`;
  // 任何阅读器页面都不显示（不只是这一篇）——在读别的文献时它是纯干扰
  if (/^\/papers\/[^/]+\/read$/.test(location.pathname)) return null;
  // 底部有输入条的页面也不显示：对话页的发送键、工作区 Allen 面板的发送键
  // 都钉在右下角，浮标会直接压在上面点不到。
  if (location.pathname.startsWith('/chat')) return null;
  if (/^\/research\/[^/]+/.test(location.pathname)) return null;

  const go = () => {
    const to = lastReader.ws ? `${readerPath}?ws=${encodeURIComponent(lastReader.ws)}` : readerPath;
    if (flying) return;
    setFlying(true);
    window.setTimeout(() => {
      setFlying(false);
      navigate(to);
    }, FLY_MS);
  };

  return (
    <>
      <button
        type="button"
        onClick={go}
        title={`继续阅读：${lastReader.title}`}
        aria-label="继续阅读上次的文献"
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        onFocus={() => setHover(true)}
        onBlur={() => setHover(false)}
        style={{
          position: 'fixed',
          right: 16,
          bottom: 16,
          zIndex: 40,
          height: 40,
          maxWidth: hover ? 280 : 40,
          display: 'inline-flex',
          alignItems: 'center',
          gap: hover ? 8 : 0,
          padding: hover ? '0 16px 0 12px' : 0,
          justifyContent: 'center',
          borderRadius: 999,
          border: `1px solid ${C.border}`,
          background: 'rgba(20, 20, 20, 0.82)',
          backdropFilter: 'blur(12px)',
          WebkitBackdropFilter: 'blur(12px)',
          color: C.text,
          cursor: 'pointer',
          boxShadow: '0 6px 20px rgba(0,0,0,0.35)',
          fontSize: 13,
          overflow: 'hidden',
          whiteSpace: 'nowrap',
          transition: 'max-width 220ms cubic-bezier(0.32,0.72,0,1), padding 220ms cubic-bezier(0.32,0.72,0,1), gap 220ms',
        }}
      >
        <span
          style={{
            animation: 'reader-arrow-nudge 1.6s ease-in-out infinite',
            display: 'inline-flex',
            flexShrink: 0,
          }}
        >
          <RedArrow size={16} direction="up" stroke />
        </span>
        <span
          style={{
            display: hover ? 'inline' : 'none',
            color: C.muted,
          }}
        >
          继续阅读
        </span>
        <span
          style={{
            display: hover ? 'inline' : 'none',
            maxWidth: 170,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            color: C.text,
          }}
        >
          {lastReader.title}
        </span>
      </button>

      {/* 飞出的「页面」：从按钮处带箭头飞向屏幕中央，随后跳转 */}
      {flying ? (
        <div
          style={{
            position: 'fixed',
            right: 24,
            bottom: 24,
            zIndex: 39,
            width: 220,
            height: 150,
            borderRadius: 12,
            border: `1px solid ${C.border}`,
            background: 'linear-gradient(135deg, rgba(30,30,30,0.95), rgba(15,15,15,0.95))',
            boxShadow: '0 18px 50px rgba(0,0,0,0.5)',
            transformOrigin: 'bottom right',
            animation: `reader-fly-out ${FLY_MS}ms cubic-bezier(0.22, 1, 0.36, 1) forwards`,
            display: 'flex',
            flexDirection: 'column',
            gap: 8,
            padding: 14,
            pointerEvents: 'none',
            overflow: 'hidden',
          }}
        >
          <RedArrow size={22} direction="up" stroke />
          <div style={{ fontSize: 12, color: C.muted }}>正在打开</div>
          <div
            style={{
              fontSize: 13,
              color: C.text,
              lineHeight: 1.4,
              overflow: 'hidden',
              display: '-webkit-box',
              WebkitLineClamp: 3,
              WebkitBoxOrient: 'vertical',
            }}
          >
            {lastReader.title}
          </div>
        </div>
      ) : null}
    </>
  );
}
