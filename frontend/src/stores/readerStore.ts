// Zustand：记住最近打开的文献阅读器，供全局「召回」浮动按钮使用。
// 轻量持久化到 localStorage，刷新后仍可一键回到上次在读的文章。
import { create } from 'zustand';

export interface LastReader {
  paperId: string;
  title: string;
  ws?: string | null;
}

const STORAGE_KEY = 'studymate.lastReader';

function load(): LastReader | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const v = JSON.parse(raw);
    if (v && typeof v.paperId === 'string') return v as LastReader;
  } catch {
    /* ignore */
  }
  return null;
}

interface ReaderState {
  lastReader: LastReader | null;
  setLastReader: (r: LastReader) => void;
  clearLastReader: () => void;
}

export const useReaderStore = create<ReaderState>((set) => ({
  lastReader: load(),
  setLastReader: (r) => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(r));
    } catch {
      /* ignore */
    }
    set({ lastReader: r });
  },
  clearLastReader: () => {
    try {
      localStorage.removeItem(STORAGE_KEY);
    } catch {
      /* ignore */
    }
    set({ lastReader: null });
  },
}));
