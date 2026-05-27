// 加载骨架屏：脉冲灰条。
import React from 'react';

export interface SkeletonProps {
  w?: number | string;
  h?: number | string;
  r?: number | string; // border-radius
  style?: React.CSSProperties;
  className?: string;
}

export function Skeleton({ w = '100%', h = 14, r = 6, style, className }: SkeletonProps) {
  return (
    <span
      aria-hidden="true"
      className={className}
      style={{
        display: 'inline-block',
        width: w,
        height: h,
        borderRadius: r,
        background:
          'linear-gradient(90deg, rgba(255,255,255,0.04) 0%, rgba(255,255,255,0.10) 50%, rgba(255,255,255,0.04) 100%)',
        backgroundSize: '200% 100%',
        animation: 'sm-skeleton-shimmer 1.4s ease-in-out infinite',
        verticalAlign: 'middle',
        ...style,
      }}
    />
  );
}

/** 预设：N 行文字骨架 */
export function SkeletonText({
  lines = 3,
  gap = 8,
  lastWidth = '70%',
}: {
  lines?: number;
  gap?: number;
  lastWidth?: string;
}) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap }}>
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton key={i} h={12} w={i === lines - 1 ? lastWidth : '100%'} />
      ))}
    </div>
  );
}

/** 预设：卡片骨架 — 标题 + 两行文字 + meta */
export function SkeletonCard() {
  return (
    <div
      style={{
        padding: 14,
        borderRadius: 10,
        border: '1px solid rgba(255,255,255,0.06)',
        background: 'rgba(255,255,255,0.02)',
        display: 'flex',
        flexDirection: 'column',
        gap: 10,
      }}
    >
      <Skeleton h={16} w="55%" />
      <Skeleton h={11} w="100%" />
      <Skeleton h={11} w="80%" />
      <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
        <Skeleton h={18} w={56} r={999} />
        <Skeleton h={18} w={44} r={999} />
      </div>
    </div>
  );
}

/** 用 React StrictMode 双挂载时也只注入一次的全局 keyframes */
let injected = false;
export function SkeletonGlobalStyles() {
  if (typeof document !== 'undefined' && !injected) {
    injected = true;
    const style = document.createElement('style');
    style.dataset.studymate = 'skeleton';
    style.textContent = `
      @keyframes sm-skeleton-shimmer {
        0%   { background-position: 200% 0; }
        100% { background-position: -200% 0; }
      }
    `;
    document.head.appendChild(style);
  }
  return null;
}
