// Zustand store: 主题列表 + 选中主题的论文 + 当前页 paper 的 topic 映射缓存。
import { create } from 'zustand';

import type {
  PaperOfTopic,
  Topic,
  TopicCreateInput,
  TopicOfPaper,
  TopicUpdateInput,
} from '../api/topicApi';
import { topicApi } from '../api/topicApi';
import { toast } from './toastStore';

export type TopicSourceFilter = 'all' | 'user' | 'auto';

interface TopicState {
  topics: Topic[];
  sourceFilter: TopicSourceFilter;
  search: string;
  isLoading: boolean;
  selectedId: string | null;
  selectedPapers: PaperOfTopic[];
  loadingPapers: boolean;
  // paper_id -> topics 映射，PapersPage 用
  paperTopics: Record<string, TopicOfPaper[]>;

  setSourceFilter: (f: TopicSourceFilter) => void;
  setSearch: (q: string) => void;
  select: (id: string | null) => Promise<void>;
  reload: () => Promise<void>;
  create: (input: TopicCreateInput) => Promise<Topic | null>;
  update: (id: string, patch: TopicUpdateInput) => Promise<Topic | null>;
  remove: (id: string) => Promise<void>;
  assignPaper: (topicId: string, paperId: string) => Promise<void>;
  unassignPaper: (topicId: string, paperId: string) => Promise<void>;
  loadPaperTopics: (paperId: string, force?: boolean) => Promise<TopicOfPaper[]>;
  invalidatePaperTopics: (paperId?: string) => void;
  merge: (sourceId: string, targetId: string) => Promise<Topic | null>;
}

export const useTopicStore = create<TopicState>((set, get) => ({
  topics: [],
  sourceFilter: 'all',
  search: '',
  isLoading: false,
  selectedId: null,
  selectedPapers: [],
  loadingPapers: false,
  paperTopics: {},

  setSourceFilter: (f) => set({ sourceFilter: f }),
  setSearch: (q) => set({ search: q }),

  reload: async () => {
    set({ isLoading: true });
    try {
      const items = await topicApi.list();
      set({ topics: items, isLoading: false });
    } catch {
      set({ isLoading: false });
    }
  },

  select: async (id) => {
    set({ selectedId: id, selectedPapers: [], loadingPapers: !!id });
    if (!id) return;
    try {
      const papers = await topicApi.listTopicPapers(id);
      set({ selectedPapers: papers, loadingPapers: false });
    } catch {
      set({ loadingPapers: false });
    }
  },

  create: async (input) => {
    try {
      const t = await topicApi.create(input);
      set((s) => ({ topics: [t, ...s.topics] }));
      toast.success('已创建主题');
      return t;
    } catch {
      return null;
    }
  },

  update: async (id, patch) => {
    try {
      const t = await topicApi.update(id, patch);
      set((s) => ({ topics: s.topics.map((x) => (x.id === id ? t : x)) }));
      toast.success('已保存');
      return t;
    } catch {
      return null;
    }
  },

  remove: async (id) => {
    try {
      await topicApi.remove(id);
      set((s) => ({
        topics: s.topics.filter((x) => x.id !== id),
        selectedId: s.selectedId === id ? null : s.selectedId,
        selectedPapers: s.selectedId === id ? [] : s.selectedPapers,
      }));
      // 失效相关 paperTopics 缓存
      set((s) => {
        const next: Record<string, TopicOfPaper[]> = {};
        for (const [pid, list] of Object.entries(s.paperTopics)) {
          next[pid] = list.filter((t) => t.topic_id !== id);
        }
        return { paperTopics: next };
      });
      toast.success('已删除');
    } catch {
      /* interceptor 已 toast */
    }
  },

  assignPaper: async (topicId, paperId) => {
    try {
      const t = await topicApi.assignPapers(topicId, [paperId]);
      set((s) => ({ topics: s.topics.map((x) => (x.id === topicId ? t : x)) }));
      // refresh paperTopics cache for this paper
      await get().loadPaperTopics(paperId, true);
      if (get().selectedId === topicId) await get().select(topicId);
      toast.success('已加入主题');
    } catch {
      /* interceptor 已 toast */
    }
  },

  unassignPaper: async (topicId, paperId) => {
    try {
      const t = await topicApi.unassignPapers(topicId, [paperId]);
      set((s) => ({ topics: s.topics.map((x) => (x.id === topicId ? t : x)) }));
      await get().loadPaperTopics(paperId, true);
      if (get().selectedId === topicId) await get().select(topicId);
      toast.success('已移出主题');
    } catch {
      /* interceptor 已 toast */
    }
  },

  loadPaperTopics: async (paperId, force = false) => {
    const cached = get().paperTopics[paperId];
    if (cached && !force) return cached;
    try {
      const items = await topicApi.listTopicsForPaper(paperId);
      set((s) => ({ paperTopics: { ...s.paperTopics, [paperId]: items } }));
      return items;
    } catch {
      return [];
    }
  },

  invalidatePaperTopics: (paperId) => {
    if (paperId == null) {
      set({ paperTopics: {} });
    } else {
      set((s) => {
        const next = { ...s.paperTopics };
        delete next[paperId];
        return { paperTopics: next };
      });
    }
  },

  merge: async (sourceId, targetId) => {
    try {
      const t = await topicApi.merge(sourceId, targetId);
      // 全量重载（merge 后多个 paper_count 变化）
      await get().reload();
      // 失效全部 paperTopics 缓存
      set({ paperTopics: {} });
      toast.success('已合并主题');
      return t;
    } catch {
      return null;
    }
  },
}));
