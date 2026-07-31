// 应用内确认 / 输入弹窗。取代 window.confirm / window.prompt：
// 原生弹窗跟全站深色玻璃质感割裂、无法本地化按钮、且在流式对话时会阻塞渲染。
import { create } from 'zustand';

export type DialogRequest =
  | {
      kind: 'confirm';
      title: string;
      message?: string;
      confirmText?: string;
      cancelText?: string;
      danger?: boolean;
    }
  | {
      kind: 'prompt';
      title: string;
      message?: string;
      label?: string;
      defaultValue?: string;
      placeholder?: string;
      confirmText?: string;
      cancelText?: string;
      /** 返回错误文案表示不通过；返回 null 表示通过 */
      validate?: (value: string) => string | null;
    };

interface Pending {
  id: string;
  req: DialogRequest;
  resolve: (v: boolean | string | null) => void;
}

interface DialogState {
  pending: Pending | null;
  open: (req: DialogRequest) => Promise<boolean | string | null>;
  settle: (id: string, value: boolean | string | null) => void;
}

export const useDialogStore = create<DialogState>((set, get) => ({
  pending: null,
  open: (req) =>
    new Promise((resolve) => {
      const prev = get().pending;
      // 同时只允许一个弹窗：新请求顶掉旧的，旧的按取消结算，避免 promise 悬挂
      if (prev) prev.resolve(prev.req.kind === 'confirm' ? false : null);
      const id =
        typeof crypto !== 'undefined' && crypto.randomUUID
          ? crypto.randomUUID()
          : `d-${Date.now()}`;
      set({ pending: { id, req, resolve } });
    }),
  settle: (id, value) => {
    const cur = get().pending;
    if (!cur || cur.id !== id) return;
    set({ pending: null });
    cur.resolve(value);
  },
}));

/** 语义同 window.confirm：确认返回 true，取消返回 false */
export async function confirmDialog(
  req: Omit<Extract<DialogRequest, { kind: 'confirm' }>, 'kind'>,
): Promise<boolean> {
  const v = await useDialogStore.getState().open({ kind: 'confirm', ...req });
  return v === true;
}

/** 语义同 window.prompt：确认返回字符串（已 trim），取消返回 null */
export async function promptDialog(
  req: Omit<Extract<DialogRequest, { kind: 'prompt' }>, 'kind'>,
): Promise<string | null> {
  const v = await useDialogStore.getState().open({ kind: 'prompt', ...req });
  return typeof v === 'string' ? v : null;
}
