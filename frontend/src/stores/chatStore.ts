// Zustand：会话列表、当前会话消息与流式输出状态。
import { create } from 'zustand';

import { chatApi } from '../api/client';
import type { ChatMode, Conversation, Message, SearchResult } from '../types';

let streamAbortController: AbortController | null = null;

interface ChatState {
  conversations: Conversation[];
  currentConversationId: string | null;
  messages: Message[];
  isStreaming: boolean;
  streamingContent: string;
  streamingSources: SearchResult[] | null;
  lastSources: SearchResult[];
  currentMode: ChatMode;

  loadConversations: () => Promise<void>;
  selectConversation: (id: string) => Promise<void>;
  createConversation: () => Promise<string>;
  updateConversationTitle: (id: string, title: string) => Promise<void>;
  deleteConversation: (id: string) => Promise<void>;
  sendMessage: (content: string) => Promise<void>;
  setMode: (mode: ChatMode) => void;
  abortStream: () => void;
}

export const useChatStore = create<ChatState>((set, get) => ({
  conversations: [],
  currentConversationId: null,
  messages: [],
  isStreaming: false,
  streamingContent: '',
  streamingSources: null,
  lastSources: [],
  currentMode: 'chat',

  loadConversations: async () => {
    const list = await chatApi.getConversations();
    set({ conversations: list });
  },

  selectConversation: async (id: string) => {
    set({ currentConversationId: id });
    const msgs = await chatApi.getMessages(id);
    set({ messages: msgs });
  },

  createConversation: async () => {
    const { conversation_id } = await chatApi.createConversation();
    await get().loadConversations();
    set({ currentConversationId: conversation_id, messages: [] });
    return conversation_id;
  },

  updateConversationTitle: async (id: string, title: string) => {
    await chatApi.updateConversationTitle(id, title);
    await get().loadConversations();
  },

  deleteConversation: async (id: string) => {
    if (get().currentConversationId === id && get().isStreaming) {
      get().abortStream();
    }
    await chatApi.deleteConversation(id);
    const wasCurrent = get().currentConversationId === id;
    await get().loadConversations();
    if (wasCurrent) {
      set({ currentConversationId: null, messages: [] });
    }
  },

  setMode: (mode) =>
    set({
      currentMode: mode,
      // 搜索模式每次进入时清空当前会话，避免沿用侧边栏旧会话 ID（库重置或无效 ID 会导致「会话不存在」）。
      ...(mode === 'search'
        ? { currentConversationId: null, messages: [] }
        : {}),
    }),

  abortStream: () => {
    streamAbortController?.abort();
    streamAbortController = null;
    set({ isStreaming: false, streamingContent: '', streamingSources: null });
  },

  sendMessage: async (content: string) => {
    const trimmed = content.trim();
    if (!trimmed || get().isStreaming) return;
    if (get().currentMode === 'research') return;

    let convId = get().currentConversationId;
    if (!convId) {
      convId = await get().createConversation();
    }

    const optimistic: Message = {
      id: `optimistic-${Date.now()}`,
      conversation_id: convId,
      role: 'user',
      content: trimmed,
      created_at: new Date().toISOString(),
    };
    set((s) => ({
      messages: [...s.messages, optimistic],
      isStreaming: true,
      streamingContent: '',
      streamingSources: null,
    }));

    const mode = get().currentMode;
    const startStream = chatApi.streamChat({
      conversation_id: convId,
      message: trimmed,
      mode,
    });

    const ac = startStream({
      onToken: (chunk) =>
        set((s) => ({
          streamingContent: s.streamingContent + chunk,
        })),
      onSources: (items) => set({ streamingSources: items }),
      onDone: async () => {
        streamAbortController = null;
        const snap = get().streamingSources ?? [];
        try {
          const msgs = await chatApi.getMessages(convId!);
          let merged: Message[] = msgs;
          if (snap.length > 0 && msgs.length > 0) {
            const lastIdx = msgs.length - 1;
            const last = msgs[lastIdx];
            if (last.role === 'assistant') {
              merged = [...msgs.slice(0, lastIdx), { ...last, sources: snap }];
            }
          }
          set({
            messages: merged,
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
            lastSources: snap,
          });
          await get().loadConversations();
        } catch {
          set({
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
            lastSources: snap,
          });
        }
      },
      onError: async (err) => {
        streamAbortController = null;
        const snap = get().streamingSources ?? [];
        try {
          const msgs = await chatApi.getMessages(convId!);
          set({
            messages: msgs,
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
            lastSources: snap.length > 0 ? snap : get().lastSources,
          });
        } catch {
          set((s) => ({
            messages: s.messages.filter((m) => m.id !== optimistic.id),
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
          }));
        }
        console.error('[chat]', err);
      },
    });
    streamAbortController = ac;
  },
}));
