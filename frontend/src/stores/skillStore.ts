import { create } from 'zustand';

import type { Skill, SkillSource, SkillUpsertInput } from '../api/skillApi';
import { skillApi } from '../api/skillApi';
import { toast } from './toastStore';

export type SkillSourceFilter = SkillSource | 'all';

interface SkillState {
  skills: Skill[];
  sourceFilter: SkillSourceFilter;
  search: string;
  isLoading: boolean;

  setSourceFilter: (f: SkillSourceFilter) => void;
  setSearch: (q: string) => void;
  reload: () => Promise<void>;
  create: (input: SkillUpsertInput) => Promise<Skill | null>;
  update: (id: string, input: SkillUpsertInput) => Promise<Skill | null>;
  upsertRaw: (id: string, raw: string) => Promise<Skill | null>;
  remove: (id: string) => Promise<void>;
  pushReload: () => Promise<void>;
}

export const useSkillStore = create<SkillState>((set, get) => ({
  skills: [],
  sourceFilter: 'all',
  search: '',
  isLoading: false,

  setSourceFilter: (f) => set({ sourceFilter: f }),
  setSearch: (q) => set({ search: q }),

  reload: async () => {
    set({ isLoading: true });
    try {
      const items = await skillApi.list();
      set({ skills: items, isLoading: false });
    } catch {
      set({ isLoading: false });
    }
  },

  create: async (input) => {
    try {
      const s = await skillApi.create(input);
      set((st) => ({ skills: [s, ...st.skills.filter((x) => x.skill_id !== s.skill_id)] }));
      toast.success('已创建');
      return s;
    } catch {
      return null;
    }
  },

  update: async (id, input) => {
    try {
      const s = await skillApi.update(id, input);
      set((st) => ({ skills: st.skills.map((x) => (x.skill_id === id ? s : x)) }));
      toast.success('已保存');
      return s;
    } catch {
      return null;
    }
  },

  upsertRaw: async (id, raw) => {
    try {
      const s = await skillApi.upsertRaw(id, raw);
      set((st) => ({ skills: [s, ...st.skills.filter((x) => x.skill_id !== s.skill_id)] }));
      toast.success('已保存');
      return s;
    } catch {
      return null;
    }
  },

  remove: async (id) => {
    try {
      await skillApi.remove(id);
      set((st) => ({ skills: st.skills.filter((x) => x.skill_id !== id) }));
      toast.success('已删除');
    } catch {
      /* interceptor 已 toast */
    }
  },

  pushReload: async () => {
    try {
      await skillApi.reload();
      await get().reload();
      toast.success('已重新加载');
    } catch {
      /* interceptor 已 toast */
    }
  },
}));
