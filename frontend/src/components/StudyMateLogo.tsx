// StudyMate logo —— Allen "A" 标识（白色外框 + 红色内三角，透明背景 PNG）
// 资源放 frontend/public/logo.png；nginx 直 serve，按 size 控制显示宽高。
import React from 'react';

interface Props {
  size?: number;        // 期望高度（px），宽度按图片原始比例
  className?: string;
  style?: React.CSSProperties;
  title?: string;
}

// 透明 PNG 原始比例（裁后 1174x979 ≈ 1.20:1）
const ASPECT = 1174 / 979;

export function StudyMateLogo({ size = 24, className, style, title }: Props) {
  const h = size;
  const w = Math.round(size * ASPECT);
  return (
    <img
      src={`${import.meta.env.BASE_URL}logo.png`}
      width={w}
      height={h}
      alt={title || 'StudyMate'}
      className={className}
      style={{
        // 防止用户 style.color 影响 img（原 SVG 用 currentColor）
        display: 'inline-block',
        verticalAlign: 'middle',
        ...style,
      }}
      draggable={false}
    />
  );
}
