export interface DebouncedPatchQueueOptions<Patch extends object, Result> {
  delayMs: number;
  send: (patch: Patch) => Promise<Result>;
  onCommitted?: (result: Result, pendingAfterCommit: Patch) => void;
  onError?: (error: unknown, retainedPatch: Patch) => void;
}

export interface DebouncedPatchQueue<Patch extends object> {
  enqueue: (patch: Patch) => void;
  flush: () => Promise<void>;
  retry: () => Promise<void>;
  pending: () => Patch;
  revision: () => number;
  dispose: (options?: { flush?: boolean }) => Promise<void>;
}

/**
 * 可复用的 debounce patch 队列：
 * - 同一 debounce 窗口内的字段更新会合并，不会互相取消；
 * - 请求严格串行，避免旧响应晚到覆盖新草稿；
 * - 请求期间产生的新 patch 会保留到下一批；
 * - 失败 patch 原样放回队列，显式 retry/下一次编辑后可重试。
 */
export function createDebouncedPatchQueue<Patch extends object, Result>(
  options: DebouncedPatchQueueOptions<Patch, Result>,
): DebouncedPatchQueue<Patch> {
  let pendingPatch = {} as Patch;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let activeDrain: Promise<void> | null = null;
  let retryAfterActive = false;
  let mutationRevision = 0;
  let disposed = false;

  const hasPending = () => Object.keys(pendingPatch).length > 0;
  const snapshot = () => ({ ...pendingPatch }) as Patch;

  const clearTimer = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const drain = async (): Promise<void> => {
    clearTimer();
    if (activeDrain) {
      await activeDrain;
      return;
    }

    activeDrain = (async () => {
      while (hasPending()) {
        const patch = pendingPatch;
        pendingPatch = {} as Patch;
        try {
          const result = await options.send(patch);
          if (!disposed) options.onCommitted?.(result, snapshot());
        } catch (error) {
          // 新输入优先：失败批次放回底层，再覆盖上期间产生的最新字段值。
          pendingPatch = { ...patch, ...pendingPatch } as Patch;
          if (!disposed) options.onError?.(error, snapshot());
          throw error;
        }
      }
    })();

    try {
      await activeDrain;
    } finally {
      activeDrain = null;
      if (retryAfterActive && hasPending() && !disposed) {
        retryAfterActive = false;
        schedule();
      } else {
        retryAfterActive = false;
      }
    }
  };

  const schedule = () => {
    clearTimer();
    timer = setTimeout(() => {
      timer = null;
      if (activeDrain) {
        // debounce 在活动请求期间到期：若该请求失败，必须重新唤醒 retained patch。
        retryAfterActive = true;
        return;
      }
      void drain().catch(() => {
        // 业务错误由请求层/onError 呈现；失败 patch 会在 finally 中重新调度。
      });
    }, options.delayMs);
  };

  return {
    enqueue(patch) {
      if (disposed) return;
      mutationRevision += 1;
      pendingPatch = { ...pendingPatch, ...patch } as Patch;
      schedule();
    },
    flush: drain,
    retry: drain,
    pending: snapshot,
    revision: () => mutationRevision,
    async dispose({ flush = false } = {}) {
      clearTimer();
      disposed = true;
      if (flush) {
        try {
          await drain();
        } catch {
          // 卸载时无法再呈现错误；失败 patch 仍保留在队列对象中，等待对象释放。
        }
      }
    },
  };
}
