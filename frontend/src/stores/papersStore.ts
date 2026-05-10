// Zustand：文献列表、待定区与分页筛选。
import { create } from 'zustand';

import { papersApi } from '../api/client';
import { toast } from './toastStore';
import type { Paper, PaperStatus } from '../types';

export type StatusFilter = PaperStatus | 'all';

interface PapersState {
  papers: Paper[];
  pendingPapers: Paper[];
  total: number;
  currentPage: number;
  statusFilter: StatusFilter;
  isLoading: boolean;

  loadPapers: (page?: number) => Promise<void>;
  loadPendingPapers: () => Promise<void>;
  updatePaperStatus: (id: string, status: PaperStatus, reason?: string) => Promise<void>;
  deletePaper: (id: string) => Promise<void>;
  setStatusFilter: (status: StatusFilter) => void;
}

export const usePapersStore = create<PapersState>((set, get) => ({
  papers: [],
  pendingPapers: [],
  total: 0,
  currentPage: 1,
  statusFilter: 'all',
  isLoading: false,

  setStatusFilter: (status) => {
    set({ statusFilter: status, currentPage: 1 });
    void get().loadPapers(1);
  },

  loadPapers: async (page?: number) => {
    const p = page ?? get().currentPage;
    set({ isLoading: true });
    try {
      const { statusFilter } = get();
      const res = await papersApi.getPapers({
        status: statusFilter === 'all' ? undefined : statusFilter,
        page: p,
        page_size: 12,
      });
      set({
        papers: res.items,
        total: res.total,
        currentPage: res.page,
        isLoading: false,
      });
    } catch {
      set({ isLoading: false });
    }
  },

  loadPendingPapers: async () => {
    try {
      const items = await papersApi.getPendingPapers();
      set({ pendingPapers: items });
    } catch {
      set({ pendingPapers: [] });
    }
  },

  updatePaperStatus: async (id, status, reason) => {
    try {
      const updated = await papersApi.updatePaperStatus(id, status, reason);
      set((s) => ({
        papers: s.papers.map((x) => (x.id === id ? updated : x)),
        pendingPapers: s.pendingPapers.filter((x) => x.id !== id),
      }));
      await get().loadPendingPapers();
      await get().loadPapers(get().currentPage);
      toast.success('操作成功');
    } catch {
      toast.error('操作失败');
    }
  },

  deletePaper: async (id) => {
    await papersApi.deletePaper(id);
    set((s) => ({
      papers: s.papers.filter((x) => x.id !== id),
      pendingPapers: s.pendingPapers.filter((x) => x.id !== id),
    }));
    await get().loadPapers(get().currentPage);
  },
}));
