// Zustand：长期记忆列表与筛选。
import { create } from 'zustand';

import { memoryApi } from '../api/memoryApi';
import type {
  Memory,
  MemoryCreateInput,
  MemoryKind,
  MemoryUpdateInput,
} from '../api/memoryApi';
import { toast } from './toastStore';

export type MemoryKindFilter = MemoryKind | 'all';

interface MemoryState {
  memories: Memory[];
  kindFilter: MemoryKindFilter;
  pinnedOnly: boolean;
  search: string;
  isLoading: boolean;

  setKindFilter: (kind: MemoryKindFilter) => void;
  setPinnedOnly: (pinned: boolean) => void;
  setSearch: (q: string) => void;
  reload: () => Promise<void>;
  create: (input: MemoryCreateInput) => Promise<Memory | null>;
  update: (id: string, patch: MemoryUpdateInput) => Promise<void>;
  togglePin: (id: string, next: boolean) => Promise<void>;
  remove: (id: string) => Promise<void>;
}

export const useMemoryStore = create<MemoryState>((set, get) => ({
  memories: [],
  kindFilter: 'all',
  pinnedOnly: false,
  search: '',
  isLoading: false,

  setKindFilter: (kind) => {
    set({ kindFilter: kind });
    void get().reload();
  },
  setPinnedOnly: (pinned) => {
    set({ pinnedOnly: pinned });
    void get().reload();
  },
  setSearch: (q) => {
    set({ search: q });
  },

  reload: async () => {
    set({ isLoading: true });
    try {
      const { kindFilter, pinnedOnly, search } = get();
      const items = await memoryApi.list({
        kind: kindFilter === 'all' ? undefined : kindFilter,
        pinned_only: pinnedOnly,
        search: search.trim() || undefined,
        limit: 100,
      });
      set({ memories: items, isLoading: false });
    } catch {
      set({ isLoading: false });
    }
  },

  create: async (input) => {
    try {
      const m = await memoryApi.create(input);
      set((s) => ({ memories: [m, ...s.memories] }));
      toast.success('已保存');
      return m;
    } catch {
      return null;
    }
  },

  update: async (id, patch) => {
    try {
      const m = await memoryApi.update(id, patch);
      set((s) => ({ memories: s.memories.map((x) => (x.id === id ? m : x)) }));
      toast.success('已更新');
    } catch {
      /* interceptor 已 toast */
    }
  },

  togglePin: async (id, next) => {
    try {
      const m = await memoryApi.togglePin(id, next);
      set((s) => ({ memories: s.memories.map((x) => (x.id === id ? m : x)) }));
    } catch {
      /* interceptor 已 toast */
    }
  },

  remove: async (id) => {
    try {
      await memoryApi.remove(id);
      set((s) => ({ memories: s.memories.filter((x) => x.id !== id) }));
      toast.success('已删除');
    } catch {
      /* interceptor 已 toast */
    }
  },
}));
