// 红箭头 SVG —— 形状取自 logo 中央红三角，向上为基础朝向。
// direction 参数控制旋转：up / right / down / left。
import React from 'react';

interface Props {
  size?: number;
  direction?: 'up' | 'right' | 'down' | 'left';
  /** transition 时长（ms），默认 200 */
  durationMs?: number;
  /** 颜色，默认取自 logo 红 #c80000 */
  color?: string;
  /** 是否描白边（深底用，默认关） */
  stroke?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

const ROTATE: Record<NonNullable<Props['direction']>, number> = {
  up: 0,
  right: 90,
  down: 180,
  left: 270,
};

export function RedArrow({
  size = 14,
  direction = 'up',
  durationMs = 200,
  color = '#c80000',
  stroke = false,
  className,
  style,
}: Props) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      className={className}
      style={{
        display: 'inline-block',
        verticalAlign: 'middle',
        transform: `rotate(${ROTATE[direction]}deg)`,
        transition: `transform ${durationMs}ms cubic-bezier(0.22, 1, 0.36, 1)`,
        ...style,
      }}
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden
    >
      <polygon
        points="50,8 92,90 50,72 8,90"
        fill={color}
        stroke={stroke ? '#ffffff' : 'none'}
        strokeWidth={stroke ? 5 : 0}
        strokeLinejoin="round"
      />
    </svg>
  );
}
