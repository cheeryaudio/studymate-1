// 懒加载边界：统一的加载占位 + 错误兜底，避免分包失败时整页白屏。
import { Component, Suspense, type ReactNode } from 'react';

import { C } from '../theme/colors';

export function LazyFallback({ label = '加载中…' }: { label?: string }) {
  return (
    <div style={{ padding: 32, color: C.muted, fontSize: 13, textAlign: 'center' }}>{label}</div>
  );
}

interface ChunkErrorBoundaryProps {
  children: ReactNode;
  label: string;
}

class ChunkErrorBoundary extends Component<ChunkErrorBoundaryProps, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error('[lazy]', this.props.label, error);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div style={{ padding: 32, color: C.errText, fontSize: 13, textAlign: 'center' }}>
        {this.props.label}加载失败
        <button
          type="button"
          onClick={() => window.location.reload()}
          style={{
            marginLeft: 10,
            background: 'transparent',
            color: C.text,
            border: `1px solid ${C.border}`,
            borderRadius: 6,
            padding: '4px 10px',
            cursor: 'pointer',
            fontSize: 12,
          }}
        >
          重新加载
        </button>
      </div>
    );
  }
}

export function LazyBoundary({
  children,
  label = '内容',
}: {
  children: ReactNode;
  label?: string;
}) {
  return (
    <ChunkErrorBoundary label={label}>
      <Suspense fallback={<LazyFallback />}>{children}</Suspense>
    </ChunkErrorBoundary>
  );
}
