export interface JsonSseEvent {
  type?: string;
  content?: unknown;
}

/** 增量 SSE JSON 行解析器；保留跨 chunk 半行，并处理流结束时的尾部数据。 */
export class JsonSseParser {
  private buffer = '';

  push(chunk: string, final = false): JsonSseEvent[] {
    this.buffer += chunk;
    const lines = this.buffer.split('\n');
    const remainder = lines.pop() ?? '';
    if (final) {
      this.buffer = '';
      if (remainder) lines.push(remainder);
    } else {
      this.buffer = remainder;
    }

    const events: JsonSseEvent[] = [];
    for (const rawLine of lines) {
      const line = rawLine.replace(/\r$/, '');
      if (!line.startsWith('data:')) continue;
      const payload = line.slice(5).trimStart();
      if (!payload) continue;
      try {
        events.push(JSON.parse(payload) as JsonSseEvent);
      } catch {
        // 单条异常事件不应终止整个流。
      }
    }
    return events;
  }

  finish(): JsonSseEvent[] {
    return this.push('', true);
  }
}
