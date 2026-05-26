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

interface ChatState {
  conversations: Conversation[];
  currentConversationId: string | null;
  messages: Message[];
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
  createConversation: () => Promise<string>;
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

  setMode: (mode) => {
    if (get().isStreaming) {
      get().abortStream();
    }
    set({ currentMode: mode });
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
    streamAbortController?.abort();
    streamAbortController = null;
    set({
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
    const modeNow = get().currentMode;
    console.log('[StudyMate chat] sendMessage called, mode:', modeNow);

    if (!trimmed && images.length === 0) {
      console.log('[StudyMate chat] sendMessage bail: empty content and no images');
      return;
    }
    if (get().isStreaming) {
      console.log('[StudyMate chat] sendMessage bail: already isStreaming');
      return;
    }

    let convId = get().currentConversationId;
    if (!convId) {
      console.log('[StudyMate chat] sendMessage: no conversation_id, creating...');
      const newId = await get().createConversation();
      convId = newId || get().currentConversationId;
      if (!convId) {
        console.error('[StudyMate chat] sendMessage: createConversation finished but conversation_id missing');
        return;
      }
      console.log('[StudyMate chat] sendMessage: created conversation_id:', convId);
    } else {
      console.log('[StudyMate chat] sendMessage: using existing conversation_id:', convId);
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
    set((s) => ({
      messages: [...s.messages, optimistic],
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
    console.log('[StudyMate chat] calling streamChat...', {
      conversation_id: convId,
      mode: streamMode,
    });
    const startStream = chatApi.streamChat(streamPayload);

    const ac = startStream({
      onConversationTitle: (title) => {
        const id = convId;
        if (!id) return;
        set((s) => ({
          conversations: s.conversations.map((c) =>
            c.id === id ? { ...c, title } : c,
          ),
        }));
      },
      onToken: (chunk) =>
        set((s) => ({
          streamingContent: s.streamingContent + chunk,
        })),
      onSources: (items) => set({ streamingSources: items }),
      onRagMeta: (meta) => set({ streamingRagMeta: meta }),
      onToolRoute: (info) => set({ streamingToolRoute: info }),
      onSkillMatch: (info) => set({ streamingSkillMatch: info }),
      onPaperCandidates: (batch) => set({ streamingCandidateBatch: batch }),
      onAgentPlan: (plan) => set({ streamingAgentPlan: plan }),
      onAgentEvent: (event) =>
        set((s) => ({ streamingAgentEvents: [...s.streamingAgentEvents, event] })),
      onThinking: (thought) =>
        set((s) => ({ streamingThoughts: [...s.streamingThoughts, thought] })),
      onDone: async () => {
        streamAbortController = null;
        const snap = get().streamingSources ?? [];
        const candidateSnap = get().streamingCandidateBatch;
        const planSnap = get().streamingAgentPlan;
        const eventSnap = get().streamingAgentEvents;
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
          if (candidateSnap) {
            merged = mergeCandidateBatch(merged, candidateSnap);
          }
          if (planSnap) {
            merged = mergeAgentPlan(merged, planSnap);
          }
          if (eventSnap.length && merged.length > 0) {
            const lastAssistant = [...merged].reverse().find((m) => m.role === 'assistant');
            if (lastAssistant) {
              merged = mergeAgentEvents(merged, lastAssistant.id, eventSnap);
            }
          }
          set({
            messages: merged,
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
            lastSources: snap,
          });
          await get().loadConversations();
        } catch {
          set({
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
            streamingRagMeta: null,
            streamingToolRoute: null,
  streamingSkillMatch: null,
            streamingCandidateBatch: null,
            streamingAgentPlan: null,
            streamingAgentEvents: [],
      streamingThoughts: [],
            lastSources: snap.length > 0 ? snap : get().lastSources,
          });
        } catch {
          set((s) => ({
            messages: s.messages.filter((m) => m.id !== optimistic.id),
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
        console.error('[chat]', err);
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
