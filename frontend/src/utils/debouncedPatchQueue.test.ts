import { afterEach, describe, expect, it, vi } from 'vitest';

import { createDebouncedPatchQueue } from './debouncedPatchQueue';

type Patch = { first?: string; second?: string };

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  vi.useRealTimers();
});

describe('createDebouncedPatchQueue', () => {
  it('merges different fields changed in the same debounce window', async () => {
    vi.useFakeTimers();
    const send = vi.fn(async (patch: Patch) => patch);
    const queue = createDebouncedPatchQueue<Patch, Patch>({ delayMs: 800, send });

    queue.enqueue({ first: 'A' });
    queue.enqueue({ second: 'B' });

    expect(send).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(800);

    expect(send).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith({ first: 'A', second: 'B' });
  });

  it('serializes requests and exposes edits made while a request is in flight', async () => {
    const first = deferred<Patch>();
    const send = vi
      .fn<(patch: Patch) => Promise<Patch>>()
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(async (patch) => patch);
    const commits: Array<{ result: Patch; pending: Patch }> = [];
    const queue = createDebouncedPatchQueue<Patch, Patch>({
      delayMs: 800,
      send,
      onCommitted: (result, pending) => commits.push({ result, pending }),
    });

    queue.enqueue({ first: 'old' });
    const flushing = queue.flush();
    await Promise.resolve();
    queue.enqueue({ second: 'new' });

    first.resolve({ first: 'server-old' });
    await flushing;

    expect(send).toHaveBeenCalledTimes(2);
    expect(send.mock.calls[1][0]).toEqual({ second: 'new' });
    expect(commits[0]).toEqual({
      result: { first: 'server-old' },
      pending: { second: 'new' },
    });
    expect(commits[1]).toEqual({ result: { second: 'new' }, pending: {} });
  });

  it('re-schedules retained patches when debounce expires during a failing request', async () => {
    vi.useFakeTimers();
    const first = deferred<Patch>();
    const send = vi
      .fn<(patch: Patch) => Promise<Patch>>()
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(async (patch) => patch);
    const queue = createDebouncedPatchQueue<Patch, Patch>({ delayMs: 800, send });

    queue.enqueue({ first: 'A' });
    const flushing = queue.flush();
    await Promise.resolve();
    queue.enqueue({ second: 'B' });
    await vi.advanceTimersByTimeAsync(800);

    first.reject(new Error('offline'));
    await expect(flushing).rejects.toThrow('offline');
    expect(send).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(800);
    expect(send).toHaveBeenCalledTimes(2);
    expect(send.mock.calls[1][0]).toEqual({ first: 'A', second: 'B' });
  });

  it('retains a failed patch for explicit retry', async () => {
    const send = vi
      .fn<(patch: Patch) => Promise<Patch>>()
      .mockRejectedValueOnce(new Error('offline'))
      .mockImplementationOnce(async (patch) => patch);
    const queue = createDebouncedPatchQueue<Patch, Patch>({ delayMs: 800, send });

    queue.enqueue({ first: 'keep-me' });
    await expect(queue.flush()).rejects.toThrow('offline');
    expect(queue.pending()).toEqual({ first: 'keep-me' });

    await queue.retry();
    expect(send).toHaveBeenCalledTimes(2);
    expect(queue.pending()).toEqual({});
  });
});
