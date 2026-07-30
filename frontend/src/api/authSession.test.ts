import { beforeEach, describe, expect, it, vi } from 'vitest';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

const values = new Map<string, string>();
vi.stubGlobal('window', {
  setTimeout,
  clearTimeout,
  location: { origin: 'http://localhost' },
});
vi.stubGlobal('localStorage', {
  getItem: (key: string) => values.get(key) ?? null,
  setItem: (key: string, value: string) => values.set(key, value),
  removeItem: (key: string) => values.delete(key),
});
const fetchMock = vi.fn();
vi.stubGlobal('fetch', fetchMock);

const { getToken, useAuthStore, waitForPendingCookieLogout } = await import('../stores/authStore');
const { handleExpiredAuth } = await import('./transport');

beforeEach(async () => {
  await waitForPendingCookieLogout();
  values.clear();
  fetchMock.mockReset();
  fetchMock.mockResolvedValue({} as Response);
  useAuthStore.setState({ token: null, username: null });
});

describe('auth session ownership', () => {
  it('ignores a 401 from an older token after a newer login', () => {
    useAuthStore.getState().setAuth('token-B', 'nik');

    expect(handleExpiredAuth('/api/papers', 'token-A')).toBe(true);
    expect(getToken()).toBe('token-B');
    expect(useAuthStore.getState().token).toBe('token-B');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('logs out when the failed request belongs to the current token', async () => {
    useAuthStore.getState().setAuth('token-A', 'nik');

    expect(handleExpiredAuth('/api/papers', 'token-A')).toBe(true);
    expect(getToken()).toBeNull();
    expect(useAuthStore.getState().token).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await waitForPendingCookieLogout();
  });

  it('deduplicates cookie logout and exposes a barrier for the next login', async () => {
    const pending = deferred<Response>();
    fetchMock.mockReturnValue(pending.promise);
    useAuthStore.getState().setAuth('token-A', 'nik');

    useAuthStore.getState().logout();
    useAuthStore.getState().logout();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    let finished = false;
    const barrier = waitForPendingCookieLogout().then(() => {
      finished = true;
    });
    await Promise.resolve();
    expect(finished).toBe(false);

    pending.resolve({} as Response);
    await barrier;
    expect(finished).toBe(true);
  });
});
