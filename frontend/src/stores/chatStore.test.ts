import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Conversation, Message } from '../types';

const chatApiMock = vi.hoisted(() => ({
  createConversation: vi.fn(),
  getConversations: vi.fn(),
  getMessages: vi.fn(),
  updateConversationTitle: vi.fn(),
  deleteConversation: vi.fn(),
  streamChat: vi.fn(),
  cancelCandidateDownload: vi.fn(),
  confirmCandidateDownloads: vi.fn(),
  confirmAgentPlan: vi.fn(),
}));

vi.mock('../api/client', () => ({ chatApi: chatApiMock }));

import { useChatStore } from './chatStore';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function conversation(id: string): Conversation {
  return {
    id,
    title: id,
    message_count: 0,
    created_at: '2026-07-30T00:00:00Z',
    updated_at: '2026-07-30T00:00:00Z',
  };
}

function message(conversationId: string, content: string): Message {
  return {
    id: `${conversationId}-${content}`,
    conversation_id: conversationId,
    role: 'assistant',
    content,
    created_at: '2026-07-30T00:00:00Z',
  };
}

beforeEach(() => {
  useChatStore.getState().abortStream();
  useChatStore.setState({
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
  });
  vi.clearAllMocks();
  chatApiMock.getConversations.mockResolvedValue([]);
});

describe('chatStore conversation ownership', () => {
  it('ignores a slower message response from the previously selected conversation', async () => {
    const a = deferred<Message[]>();
    const b = deferred<Message[]>();
    chatApiMock.getMessages.mockImplementation((id: string) =>
      id === 'A' ? a.promise : b.promise,
    );

    const selectingA = useChatStore.getState().selectConversation('A');
    const selectingB = useChatStore.getState().selectConversation('B');

    b.resolve([message('B', 'from-B')]);
    await selectingB;
    a.resolve([message('A', 'from-A')]);
    await selectingA;

    expect(useChatStore.getState().currentConversationId).toBe('B');
    expect(useChatStore.getState().messages).toEqual([message('B', 'from-B')]);
  });

  it('aborts and ignores callbacks from a stream after switching conversations', async () => {
    let handlers: any;
    const controller = new AbortController();
    chatApiMock.streamChat.mockReturnValue((value: any) => {
      handlers = value;
      return controller;
    });
    chatApiMock.getMessages.mockResolvedValue([message('B', 'history-B')]);
    useChatStore.setState({ currentConversationId: 'A', messages: [] });

    await useChatStore.getState().sendMessage('hello');
    expect(useChatStore.getState().isStreaming).toBe(true);

    await useChatStore.getState().selectConversation('B');
    expect(controller.signal.aborted).toBe(true);

    handlers.onToken('must-not-leak');
    await handlers.onDone();

    expect(useChatStore.getState().currentConversationId).toBe('B');
    expect(useChatStore.getState().messages).toEqual([message('B', 'history-B')]);
    expect(useChatStore.getState().streamingContent).toBe('');
  });

  it('commits a completed stream only to its owning conversation', async () => {
    let handlers: any;
    chatApiMock.streamChat.mockReturnValue((value: any) => {
      handlers = value;
      return new AbortController();
    });
    chatApiMock.getMessages.mockResolvedValue([message('A', 'server-answer')]);
    useChatStore.setState({ currentConversationId: 'A', messages: [] });

    await useChatStore.getState().sendMessage('hello');
    handlers.onToken('partial');
    await handlers.onDone();

    expect(useChatStore.getState().messages).toEqual([message('A', 'server-answer')]);
    expect(useChatStore.getState().isStreaming).toBe(false);
    expect(useChatStore.getState().activeStream).toBeNull();
  });

  it('allows only one initial send to create a conversation and start a stream', async () => {
    const created = deferred<{ conversation_id: string; created_at: string }>();
    chatApiMock.createConversation.mockReturnValue(created.promise);
    chatApiMock.streamChat.mockReturnValue(() => new AbortController());

    const first = useChatStore.getState().sendMessage('first');
    const second = useChatStore.getState().sendMessage('second');
    expect(chatApiMock.createConversation).toHaveBeenCalledTimes(1);

    created.resolve({ conversation_id: 'new', created_at: 'now' });
    await Promise.all([first, second]);

    expect(chatApiMock.streamChat).toHaveBeenCalledTimes(1);
    expect(useChatStore.getState().currentConversationId).toBe('new');
    expect(useChatStore.getState().isStreaming).toBe(true);
  });

  it('does not let a delayed create override a newer conversation selection', async () => {
    const created = deferred<{ conversation_id: string; created_at: string }>();
    chatApiMock.createConversation.mockReturnValue(created.promise);
    chatApiMock.getMessages.mockResolvedValue([message('B', 'history-B')]);
    chatApiMock.streamChat.mockReturnValue(() => new AbortController());

    const sending = useChatStore.getState().sendMessage('first');
    await useChatStore.getState().selectConversation('B');
    created.resolve({ conversation_id: 'late', created_at: 'now' });
    await sending;

    expect(useChatStore.getState().currentConversationId).toBe('B');
    expect(useChatStore.getState().messages).toEqual([message('B', 'history-B')]);
    expect(useChatStore.getState().isStartingStream).toBe(false);
    expect(chatApiMock.streamChat).not.toHaveBeenCalled();
  });

  it('does not clear a newer selection when deleting the previous conversation finishes late', async () => {
    const deletion = deferred<void>();
    chatApiMock.deleteConversation.mockReturnValue(deletion.promise);
    chatApiMock.getMessages.mockResolvedValue([message('B', 'history-B')]);
    useChatStore.setState({ currentConversationId: 'A', messages: [message('A', 'history-A')] });

    const deleting = useChatStore.getState().deleteConversation('A');
    await useChatStore.getState().selectConversation('B');
    deletion.resolve();
    await deleting;

    expect(useChatStore.getState().currentConversationId).toBe('B');
    expect(useChatStore.getState().messages).toEqual([message('B', 'history-B')]);
  });

  it('ignores an older conversation-list response', async () => {
    const first = deferred<Conversation[]>();
    const second = deferred<Conversation[]>();
    chatApiMock.getConversations
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise);

    const loadingFirst = useChatStore.getState().loadConversations();
    const loadingSecond = useChatStore.getState().loadConversations();
    second.resolve([conversation('new')]);
    await loadingSecond;
    first.resolve([conversation('old')]);
    await loadingFirst;

    expect(useChatStore.getState().conversations).toEqual([conversation('new')]);
  });
});
