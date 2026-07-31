// UI 基元统一出口。新页面只从这里取控件，不要再手写内联 style 拼按钮/卡片。
export { Badge, type BadgeProps, type BadgeTone } from './Badge';
export { Button, type ButtonProps, type ButtonSize, type ButtonVariant } from './Button';
export { Card, CardHeader, CARD_BASE, type CardHeaderProps, type CardProps } from './Card';
export { DialogHost } from './DialogHost';
export { EmptyState, type EmptyStateProps } from './EmptyState';
export { Field, Input, Textarea, type InputProps, type TextareaProps } from './Input';
export { PageHeader, PageShell, type PageHeaderProps, type PageShellProps } from './PageShell';
export { SegmentedTabs, type SegmentedTabsProps } from './SegmentedTabs';
export {
  Skeleton,
  SkeletonCard,
  SkeletonGlobalStyles,
  SkeletonText,
  type SkeletonProps,
} from './Skeleton';
