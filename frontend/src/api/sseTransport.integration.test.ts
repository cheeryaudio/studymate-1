import { describe, expect, it, vi } from 'vitest';

const values = new Map<string, string>([['studymate.token', 'token-A']]);
vi.stubGlobal('localStorage', {
  getItem: (key: string) => values.get(key) ?? null,
  setItem: (key: string, value: string) => values.set(key, value),
  removeItem: (key: string) => values.delete(key),
});

const fetchMock = vi.fn();
vi.stubGlobal('fetch', fetchMock);

const { chatApi } = await import('./client');

function responseWith(body: string): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(body));
        controller.close();
      },
    }),
    { status: 200 },
  );
}

describe('chat SSE termination semantics', () => {
  it('reports EOF without done/error as an interrupted stream', async () => {
    fetchMock.mockResolvedValueOnce(responseWith('data: {"type":"token","content":"partial"}\n'));
    const tokens: string[] = [];
    const result = await new Promise<string>((resolve) => {
      chatApi.streamChat({ conversation_id: 'A', message: 'x', mode: 'ask' })({
        onToken: (token) => tokens.push(token),
        onDone: () => resolve('done'),
        onError: resolve,
      });
    });

    expect(tokens).toEqual(['partial']);
    expect(result).toBe('响应流意外中断');
  });

  it('treats an explicit done event as success', async () => {
    fetchMock.mockResolvedValueOnce(responseWith('data: {"type":"done"}\n'));
    const result = await new Promise<string>((resolve) => {
      chatApi.streamChat({ conversation_id: 'A', message: 'x', mode: 'ask' })({
        onToken: () => undefined,
        onDone: () => resolve('done'),
        onError: resolve,
      });
    });

    expect(result).toBe('done');
  });
});
