// 右下角全局 Toast。
import { create } from 'zustand';

export interface ToastEntry {
  id: string;
  type: 'success' | 'error' | 'info';
  message: string;
}

interface ToastState {
  items: ToastEntry[];
  push: (entry: Omit<ToastEntry, 'id'>) => void;
  dismiss: (id: string) => void;
}

export const useToastStore = create<ToastState>((set, get) => ({
  items: [],
  push: (entry) => {
    const id =
      typeof crypto !== 'undefined' && crypto.randomUUID
        ? crypto.randomUUID()
        : `t-${Date.now()}-${Math.random()}`;
    set((s) => ({ items: [...s.items, { ...entry, id }] }));
    window.setTimeout(() => get().dismiss(id), 3000);
  },
  dismiss: (id) => set((s) => ({ items: s.items.filter((x) => x.id !== id) })),
}));

export const toast = {
  success: (message: string) => useToastStore.getState().push({ type: 'success', message }),
  error: (message: string) => useToastStore.getState().push({ type: 'error', message }),
  info: (message: string) => useToastStore.getState().push({ type: 'info', message }),
};
