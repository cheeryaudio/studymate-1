import { describe, expect, it } from 'vitest';

import { JsonSseParser } from './sseParser';

describe('JsonSseParser', () => {
  it('preserves partial lines across chunks', () => {
    const parser = new JsonSseParser();
    expect(parser.push('data: {"type":"tok')).toEqual([]);
    expect(parser.push('en","content":"A"}\n')).toEqual([
      { type: 'token', content: 'A' },
    ]);
  });

  it('accepts data fields with or without a space and flushes a final line', () => {
    const parser = new JsonSseParser();
    expect(
      parser.push(
        ': keepalive\ndata:{"type":"token","content":"A"}\r\ndata: {"type":"done"}',
        true,
      ),
    ).toEqual([
      { type: 'token', content: 'A' },
      { type: 'done' },
    ]);
  });

  it('ignores malformed events without dropping later valid events', () => {
    const parser = new JsonSseParser();
    expect(
      parser.push('data: not-json\ndata: {"type":"token","content":"ok"}\n'),
    ).toEqual([{ type: 'token', content: 'ok' }]);
  });
});
