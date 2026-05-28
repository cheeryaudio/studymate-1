// StudyMate logo —— Allen "A" 标识（白色外框 + 红色内三角，透明背景 PNG）
// 资源放 frontend/public/logo.png；nginx 直 serve，按 size 控制显示宽高。
import React from 'react';

interface Props {
  size?: number;        // 期望高度（px），宽度按图片原始比例
  className?: string;
  style?: React.CSSProperties;
  title?: string;
}

// 透明 PNG 比例：1174x1236 ≈ 0.95:1（高 > 宽）。
// 原图横向 A 张腿很宽显得"扁胖"，加垂直透明 padding 后视觉重心收窄。
const ASPECT = 1174 / 1236;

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
