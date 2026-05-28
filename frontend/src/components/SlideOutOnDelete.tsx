// 删除动画 wrapper：deleting=true 时给被包裹元素加红箭头领头 + 向左滑出 fade-out 350ms。
// 用法：
//   <SlideOutOnDelete deleting={deletingId === item.id}>
//     <YourCard />
//   </SlideOutOnDelete>
// 父级触发删除时 setDeletingId(id)，setTimeout 350ms 再真正调 API 卸 item。
// 见 main.tsx 里的 sm-row-slide-out / sm-arrow-lead-left keyframes 与 .sm-row-deleting class。
import React from 'react';
import { RedArrow } from './RedArrow';

export interface SlideOutOnDeleteProps {
  deleting: boolean;
  /** 箭头大小，默认 22 */
  arrowSize?: number;
  /** 箭头与元素左边缘距离（正值容器内、负值容器外）；默认 4 */
  arrowOffsetLeft?: number;
  /** 外层元素的 className，会跟 sm-row-deleting 合并 */
  className?: string;
  /** 外层元素的额外 style */
  style?: React.CSSProperties;
  children: React.ReactNode;
}

export function SlideOutOnDelete({
  deleting,
  arrowSize = 22,
  arrowOffsetLeft = 4,
  className,
  style,
  children,
}: SlideOutOnDeleteProps) {
  const finalClassName = [className, deleting ? 'sm-row-deleting' : '']
    .filter(Boolean)
    .join(' ');
  return (
    <div
      className={finalClassName || undefined}
      style={{ position: 'relative', ...(style || {}) }}
    >
      {deleting ? (
        <RedArrow
          size={arrowSize}
          direction="left"
          durationMs={0}
          style={{
            position: 'absolute',
            left: arrowOffsetLeft,
            top: '50%',
            transform: 'translateY(-50%) rotate(270deg)',
            animation: 'sm-arrow-lead-left 350ms cubic-bezier(0.65, 0, 0.35, 1) forwards',
            zIndex: 5,
            filter: 'drop-shadow(0 2px 6px rgba(200,0,0,0.6))',
            pointerEvents: 'none',
          }}
        />
      ) : null}
      {children}
    </div>
  );
}
