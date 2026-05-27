// 段控件：胶囊条 + 滑动指示器。
import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { C } from '../../theme/colors';

export interface SegmentedTabsProps<T extends string> {
  value: T;
  onChange: (key: T) => void;
  items: { key: T; label: string; icon?: React.ReactNode }[];
  size?: 'sm' | 'md';
}

export function SegmentedTabs<T extends string>(props: SegmentedTabsProps<T>) {
  const { value, onChange, items, size = 'md' } = props;
  const containerRef = useRef<HTMLDivElement | null>(null);
  const btnRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const [ind, setInd] = useState<{ left: number; width: number; ready: boolean }>({
    left: 0,
    width: 0,
    ready: false,
  });

  const recalc = () => {
    const c = containerRef.current;
    const b = btnRefs.current.get(value);
    if (!c || !b) return;
    const cRect = c.getBoundingClientRect();
    const bRect = b.getBoundingClientRect();
    setInd({ left: bRect.left - cRect.left, width: bRect.width, ready: true });
  };

  useLayoutEffect(recalc, [value]);
  useEffect(() => {
    const onResize = () => recalc();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const padY = size === 'sm' ? 5 : 7;
  const padX = size === 'sm' ? 12 : 16;
  const fontSize = size === 'sm' ? 12 : 13;

  return (
    <div
      ref={containerRef}
      role="tablist"
      style={{
        position: 'relative',
        display: 'inline-flex',
        padding: 4,
        background: 'rgba(255,255,255,0.04)',
        border: `1px solid ${C.border}`,
        borderRadius: 999,
        boxShadow: 'inset 0 1px 0 rgba(255,255,255,0.03)',
      }}
    >
      {/* 滑动指示器 */}
      <span
        aria-hidden="true"
        style={{
          position: 'absolute',
          top: 4,
          bottom: 4,
          left: ind.left,
          width: ind.width,
          borderRadius: 999,
          background: 'rgba(255,255,255,0.10)',
          border: '1px solid rgba(255,255,255,0.14)',
          transition: ind.ready
            ? 'left 280ms cubic-bezier(0.22, 1, 0.36, 1), width 280ms cubic-bezier(0.22, 1, 0.36, 1)'
            : 'none',
          pointerEvents: 'none',
          boxShadow: '0 2px 8px rgba(0,0,0,0.25)',
        }}
      />
      {items.map((t) => {
        const active = value === t.key;
        return (
          <button
            key={t.key}
            ref={(el) => {
              if (el) btnRefs.current.set(t.key, el);
              else btnRefs.current.delete(t.key);
            }}
            role="tab"
            aria-selected={active}
            type="button"
            onClick={() => onChange(t.key)}
            style={{
              position: 'relative',
              zIndex: 1,
              border: 'none',
              background: 'transparent',
              color: active ? C.text : C.muted,
              padding: `${padY}px ${padX}px`,
              fontSize,
              fontWeight: active ? 600 : 500,
              letterSpacing: '-0.005em',
              cursor: 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              transition: 'color 220ms cubic-bezier(0.22, 1, 0.36, 1)',
              whiteSpace: 'nowrap',
            }}
          >
            {t.icon}
            {t.label}
          </button>
        );
      })}
    </div>
  );
}
