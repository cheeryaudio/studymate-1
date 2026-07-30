import { getToken } from '../stores/authStore';
import { apiUrl } from './baseUrl';
import { JsonSseParser, type JsonSseEvent } from './sseParser';
import { extractApiErrorDetail, handleExpiredAuth } from './transport';

export type { JsonSseEvent } from './sseParser';

export interface JsonSseHandlers {
  onEvent: (event: JsonSseEvent) => void;
  onClose: () => void;
  onError: (message: string) => void;
}

export function createJsonSsePostStream(
  path: string,
  body: unknown,
  handlers: JsonSseHandlers,
): AbortController {
  const controller = new AbortController();
  void (async () => {
    try {
      const token = getToken();
      const response = await fetch(apiUrl(path), {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { 'X-Auth-Token': token } : {}),
        },
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      if (!response.ok) {
        if (response.status === 401) handleExpiredAuth(path, token ?? '');
        const text = await response.text().catch(() => response.statusText);
        let message = text || `HTTP ${response.status}`;
        try {
          message = extractApiErrorDetail(JSON.parse(text) as { detail?: unknown }) || message;
        } catch {
          // 非 JSON 错误体按原文返回。
        }
        handlers.onError(message);
        return;
      }
      if (!response.body) {
        handlers.onError('响应流为空');
        return;
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      const parser = new JsonSseParser();
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        for (const event of parser.push(decoder.decode(value, { stream: true }))) {
          handlers.onEvent(event);
        }
      }
      for (const event of parser.push(decoder.decode(), true)) handlers.onEvent(event);
      handlers.onClose();
    } catch (error: unknown) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      handlers.onError(error instanceof Error ? error.message : String(error));
    }
  })();
  return controller;
}
