// Zustand：会话列表、当前会话消息与流式输出状态。
import { create } from 'zustand';

import { chatApi } from '../api/client';
import type {
  AgentEvent,
  AgentPlan,
  ChatMode,
  Conversation,
  Message,
  PaperCandidateBatch,
  RagMeta,
  SearchResult,
  SkillMatchInfo,
  ToolRouteInfo,
} from '../types';

let streamAbortController: AbortController | null = null;
let nextConversationLoadId = 0;
let nextConversationListLoadId = 0;
let nextNavigationId = 0;
let nextSendStartId = 0;
let nextStreamRunId = 0;

interface ChatState {
  conversations: Conversation[];
  currentConversationId: string | null;
  messages: Message[];
  activeConversationLoad: { conversationId: string; requestId: number } | null;
  activeStream: { conversationId: string; runId: number } | null;
  isStartingStream: boolean;
  deletingConversationId: string | null;
  isStreaming: boolean;
  streamingContent: string;
  streamingSources: SearchResult[] | null;
  streamingRagMeta: RagMeta | null;
  streamingToolRoute: ToolRouteInfo | null;
  streamingSkillMatch: SkillMatchInfo | null;
  streamingCandidateBatch: PaperCandidateBatch | null;
  streamingAgentPlan: AgentPlan | null;
  streamingAgentEvents: AgentEvent[];
  /** Agent 调工具前的简短思考流；本轮每 step 至多一条。流结束后留作 UI 历史。 */
  streamingThoughts: { id: string; step: number; text: string }[];
  lastSources: SearchResult[];
  currentMode: ChatMode;
  /** 从快捷指令页跳转时预填输入框 */
  chatIntent: { message: string; mode: ChatMode } | null;

  loadConversations: () => Promise<void>;
  selectConversation: (id: string) => Promise<void>;
  createConversation: (options?: { preservePendingSend?: boolean }) => Promise<string>;
  updateConversationTitle: (id: string, title: string) => Promise<void>;
  deleteConversation: (id: string) => Promise<void>;
  sendMessage: (
    content: string,
    options?: { sources?: string[]; images?: string[] },
  ) => Promise<void>;
  cancelCandidateDownload: (batchId: string, paperId: string) => Promise<void>;
  confirmCandidateDownloads: (batchId: string) => Promise<void>;
  confirmAgentPlan: (planId: string) => Promise<void>;
  setMode: (mode: ChatMode) => void;
  setChatIntent: (message: string, mode?: ChatMode) => void;
  takeChatIntent: () => { message: string; mode: ChatMode } | null;
  abortStream: () => void;
}

function mergeCandidateBatch(messages: Message[], batch: PaperCandidateBatch): Message[] {
  return messages.map((m) =>
    m.id === batch.assistant_message_id || m.candidate_batch?.id === batch.id
      ? { ...m, candidate_batch: batch }
      : m,
  );
}

function mergeAgentPlan(messages: Message[], plan: AgentPlan): Message[] {
  return messages.map((m) =>
    m.id === plan.assistant_message_id || m.agent_plan?.id === plan.id
      ? { ...m, agent_plan: plan }
      : m,
  );
}

function mergeAgentEvents(messages: Message[], messageId: string, events: AgentEvent[]): Message[] {
  if (!events.length) return messages;
  return messages.map((m) =>
    m.id === messageId
      ? {
          ...m,
          agent_events: [...(m.agent_events ?? []), ...events].filter(
            (event, idx, all) => all.findIndex((x) => x.id === event.id) === idx,
          ),
        }
      : m,
  );
}

export const useChatStore = create<ChatState>((set, get) => ({
  conversations: [],
  currentConversationId: null,
  messages: [],
  activeConversationLoad: null,
  activeStream: null,
  isStartingStream: false,
  deletingConversationId: null,
  isStreaming: false,
  streamingContent: '',
  streamingSources: null,
  streamingRagMeta: null,
  streamingToolRoute: null,
  streamingSkillMatch: null,
  streamingCandidateBatch: null,
  streamingAgentPlan: null,
  streamingAgentEvents: [],
  streamingThoughts: [],
  lastSources: [],
  currentMode: 'ask',
  chatIntent: null,

  loadConversations: async () => {
    const requestId = ++nextConversationListLoadId;
    const conversations = await chatApi.getConversations();
    if (requestId === nextConversationListLoadId) set({ conversations });
  },

  selectConversation: async (id: string) => {
    const state = get();
    if (state.deletingConversationId === id) return;
    nextNavigationId += 1;
    nextSendStartId += 1;
    if (state.isStartingStream) set({ isStartingStream: false });
    if (state.isStreaming) {
      if (state.activeStream?.conversationId === id) return;
      state.abortStream();
    }
    const requestId = ++nextConversationLoadId;
    set({
      currentConversationId: id,
      messages: [],
      activeConversationLoad: { conversationId: id, requestId },
    });
    try {
      const messages = await chatApi.getMessages(id);
      const current = get();
      if (
        current.currentConversationId === id &&
        current.activeConversationLoad?.conversationId === id &&
        current.activeConversationLoad.requestId === requestId
      ) {
        set({ messages, activeConversationLoad: null });
      }
    } catch (error) {
      const current = get();
      if (current.activeConversationLoad?.requestId === requestId) {
        set({ activeConversationLoad: null });
      }
      throw error;
    }
  },

  createConversation: async (options) => {
    if (!options?.preservePendingSend) {
      nextSendStartId += 1;
      set({ isStartingStream: false });
    }
    if (get().isStreaming) get().abortStream();
    const navigationId = ++nextNavigationId;
    const { conversation_id } = await chatApi.createConversation();
    if (navigationId === nextNavigationId) {
      nextConversationLoadId += 1;
      set({
        currentConversationId: conversation_id,
        messages: [],
        activeConversationLoad: null,
      });
    }
    await get().loadConversations();
    return conversation_id;
  },

  updateConversationTitle: async (id: string, title: string) => {
    await chatApi.updateConversationTitle(id, title);
    await get().loadConversations();
  },

  deleteConversation: async (id: string) => {
    const state = get();
    nextNavigationId += 1;
    nextSendStartId += 1;
    if (state.activeStream?.conversationId === id) state.abortStream();
    const wasCurrent = state.currentConversationId === id;
    nextConversationLoadId += 1;
    set({
      deletingConversationId: id,
      isStartingStream: false,
      ...(wasCurrent
        ? { currentConversationId: null, messages: [], activeConversationLoad: null }
        : {}),
    });
    try {
      await chatApi.deleteConversation(id);
      await get().loadConversations();
    } finally {
      if (get().deletingConversationId === id) set({ deletingConversationId: null });
    }
  },

  setMode: (mode) => {
    nextSendStartId += 1;
    if (get().isStreaming) get().abortStream();
    set({ currentMode: mode, isStartingStream: false });
  },

  setChatIntent: (message, mode = 'ask') => {
    set({ chatIntent: { message: message.trim(), mode } });
  },

  takeChatIntent: () => {
    const intent = get().chatIntent;
    if (!intent) return null;
    set({ chatIntent: null });
    return intent;
  },

  abortStream: () => {
    nextSendStartId += 1;
    nextStreamRunId += 1;
    streamAbortController?.abort();
    streamAbortController = null;
    set({
      activeStream: null,
      isStartingStream: false,
      isStreaming: false,
      streamingContent: '',
      streamingSources: null,
      streamingRagMeta: null,
      streamingToolRoute: null,
  streamingSkillMatch: null,
      streamingCandidateBatch: null,
      streamingAgentPlan: null,
      streamingAgentEvents: [],
  streamingThoughts: [],
    });
  },

  sendMessage: async (
    content: string,
    options?: { sources?: string[]; images?: string[] },
  ) => {
    const trimmed = content.trim();
    const images = (options?.images ?? []).filter(
      (s) => typeof s === 'string' && s.startsWith('data:image/'),
    );
    const initialState = get();
    const modeNow = initialState.currentMode;

    if (!trimmed && images.length === 0) return;
    if (initialState.isStreaming || initialState.isStartingStream) return;

    const sendStartId = ++nextSendStartId;
    set({ isStartingStream: true });

    let convId = initialState.currentConversationId;
    try {
      if (!convId) {
        const newId = await get().createConversation({ preservePendingSend: true });
        if (
          nextSendStartId !== sendStartId ||
          get().currentConversationId !== newId
        ) {
          if (nextSendStartId === sendStartId) set({ isStartingStream: false });
          return;
        }
        convId = newId;
      }
      if (
        nextSendStartId !== sendStartId ||
        !convId ||
        get().deletingConversationId === convId ||
        get().currentConversationId !== convId
      ) {
        if (nextSendStartId === sendStartId) set({ isStartingStream: false });
        return;
      }
    } catch (error) {
      if (nextSendStartId === sendStartId) set({ isStartingStream: false });
      throw error;
    }

    // 乐观更新时把图临时拼到 content 末尾，让本地立刻能看到（用 data URL；
    // 服务器持久化后会回写为 /static/uploads/... 的 web URL，下次拉历史还在）。
    const optimisticContent = images.length
      ? `${trimmed}\n\n${images.map((u) => `![image](${u})`).join('\n')}`
      : trimmed;
    const optimistic: Message = {
      id: `optimistic-${Date.now()}`,
      conversation_id: convId,
      role: 'user',
      content: optimisticContent,
      created_at: new Date().toISOString(),
    };
    const runId = ++nextStreamRunId;
    nextConversationLoadId += 1;
    const isActiveRun = () => {
      const current = get();
      return (
        current.activeStream?.runId === runId &&
        current.activeStream.conversationId === convId
      );
    };
    set((s) => ({
      messages: [...s.messages, optimistic],
      activeConversationLoad: null,
      activeStream: { conversationId: convId, runId },
      isStartingStream: false,
      isStreaming: true,
      streamingContent: '',
      streamingSources: null,
      streamingRagMeta: null,
      streamingToolRoute: null,
  streamingSkillMatch: null,
      streamingCandidateBatch: null,
      streamingAgentPlan: null,
      streamingAgentEvents: [],
  streamingThoughts: [],
    }));

    const streamMode = modeNow;
    const streamPayload: Parameters<typeof chatApi.streamChat>[0] = {
      conversation_id: convId,
      message: trimmed,
      mode: streamMode,
    };
    const defaultSources = ['arxiv', 'pubmed'];
    streamPayload.sources = options?.sources?.length ? options.sources : defaultSources;
    if (images.length) {
      streamPayload.images = images;
    }
    const startStream = chatApi.streamChat(streamPayload);

    const ac = startStream({
      onConversationTitle: (title) => {
        if (!isActiveRun()) return;
        set((state) => ({
          conversations: state.conversations.map((conversation) =>
            conversation.id === convId ? { ...conversation, title } : conversation,
          ),
        }));
      },
      onToken: (chunk) => {
        if (!isActiveRun()) return;
        set((state) => ({ streamingContent: state.streamingContent + chunk }));
      },
      onSources: (items) => {
        if (isActiveRun()) set({ streamingSources: items });
      },
      onRagMeta: (meta) => {
        if (isActiveRun()) set({ streamingRagMeta: meta });
      },
      onToolRoute: (info) => {
        if (isActiveRun()) set({ streamingToolRoute: info });
      },
      onSkillMatch: (info) => {
        if (isActiveRun()) set({ streamingSkillMatch: info });
      },
      onPaperCandidates: (batch) => {
        if (isActiveRun()) set({ streamingCandidateBatch: batch });
      },
      onAgentPlan: (plan) => {
        if (isActiveRun()) set({ streamingAgentPlan: plan });
      },
      onAgentEvent: (event) => {
        if (!isActiveRun()) return;
        set((state) => ({ streamingAgentEvents: [...state.streamingAgentEvents, event] }));
      },
      onThinking: (thought) => {
        if (!isActiveRun()) return;
        set((state) => ({ streamingThoughts: [...state.streamingThoughts, thought] }));
      },
      onDone: async () => {
        if (!isActiveRun()) return;
        streamAbortController = null;
        const snapshot = get();
        const sources = snapshot.streamingSources ?? [];
        const candidate = snapshot.streamingCandidateBatch;
        const plan = snapshot.streamingAgentPlan;
        const events = snapshot.streamingAgentEvents;
        try {
          const messages = await chatApi.getMessages(convId);
          if (!isActiveRun()) return;
          if (get().currentConversationId !== convId) {
            get().abortStream();
            return;
          }
          let merged = messages;
          if (sources.length > 0 && messages.length > 0) {
            const lastIndex = messages.length - 1;
            const last = messages[lastIndex];
            if (last.role === 'assistant') {
              merged = [...messages.slice(0, lastIndex), { ...last, sources }];
            }
          }
          if (candidate) merged = mergeCandidateBatch(merged, candidate);
          if (plan) merged = mergeAgentPlan(merged, plan);
          if (events.length && merged.length > 0) {
            const lastAssistant = [...merged].reverse().find((message) => message.role === 'assistant');
            if (lastAssistant) merged = mergeAgentEvents(merged, lastAssistant.id, events);
          }
          set({
            messages: merged,
            activeStream: null,
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
            streamingRagMeta: null,
            streamingToolRoute: null,
            streamingSkillMatch: null,
            streamingCandidateBatch: null,
            streamingAgentPlan: null,
            streamingAgentEvents: [],
            streamingThoughts: [],
            lastSources: sources,
          });
          void get().loadConversations();
        } catch {
          if (!isActiveRun()) return;
          set({
            activeStream: null,
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
            streamingRagMeta: null,
            streamingToolRoute: null,
            streamingSkillMatch: null,
            streamingCandidateBatch: null,
            streamingAgentPlan: null,
            streamingAgentEvents: [],
            streamingThoughts: [],
            lastSources: sources,
          });
        }
      },
      onError: async (error) => {
        if (!isActiveRun()) return;
        streamAbortController = null;
        const sources = get().streamingSources ?? [];
        try {
          const messages = await chatApi.getMessages(convId);
          if (!isActiveRun()) return;
          if (get().currentConversationId !== convId) {
            get().abortStream();
            return;
          }
          set({
            messages,
            activeStream: null,
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
            streamingRagMeta: null,
            streamingToolRoute: null,
            streamingSkillMatch: null,
            streamingCandidateBatch: null,
            streamingAgentPlan: null,
            streamingAgentEvents: [],
            streamingThoughts: [],
            lastSources: sources.length > 0 ? sources : get().lastSources,
          });
        } catch {
          if (!isActiveRun()) return;
          set((state) => ({
            messages: state.messages.filter((message) => message.id !== optimistic.id),
            activeStream: null,
            streamingContent: '',
            isStreaming: false,
            streamingSources: null,
            streamingRagMeta: null,
            streamingToolRoute: null,
            streamingSkillMatch: null,
            streamingCandidateBatch: null,
            streamingAgentPlan: null,
            streamingAgentEvents: [],
            streamingThoughts: [],
          }));
        }
        console.error('[chat]', error);
      },
    });
    streamAbortController = ac;
  },

  cancelCandidateDownload: async (batchId, paperId) => {
    const batch = await chatApi.cancelCandidateDownload(batchId, paperId);
    set((s) => ({
      messages: mergeCandidateBatch(s.messages, batch),
      streamingCandidateBatch:
        s.streamingCandidateBatch?.id === batch.id ? batch : s.streamingCandidateBatch,
    }));
  },

  confirmCandidateDownloads: async (batchId) => {
    const batch = await chatApi.confirmCandidateDownloads(batchId);
    set((s) => ({
      messages: mergeCandidateBatch(s.messages, batch),
      streamingCandidateBatch:
        s.streamingCandidateBatch?.id === batch.id ? batch : s.streamingCandidateBatch,
    }));
  },

  confirmAgentPlan: async (planId) => {
    const updated = await chatApi.confirmAgentPlan(planId);
    set((s) => ({
      messages: s.messages.map((m) => (m.id === updated.id ? updated : m)),
    }));
  },
}));
