/**
 * 在浏览器中探测可用的 Ollama 根地址（Docker 优先 host.docker.internal）。
 * GET {候选}/api/tags，单候选 2s 超时；任意完成且无网络层错误即视为可用（含非 2xx）。
 */
export type DetectOllamaUrlResult = { url: string; detected: boolean };

export async function detectOllamaUrl(
  port = 11434,
  options?: { signal?: AbortSignal },
): Promise<DetectOllamaUrlResult> {
  const signal = options?.signal;
  const candidates = [
    `http://host.docker.internal:${port}`,
    `http://localhost:${port}`,
    `http://127.0.0.1:${port}`,
  ];
  const fallback: DetectOllamaUrlResult = {
    url: `http://localhost:${port}/v1`,
    detected: false,
  };

  for (const base of candidates) {
    if (signal?.aborted) break;
    const inner = new AbortController();
    const t = window.setTimeout(() => inner.abort(), 2000);
    const onParentAbort = () => inner.abort();
    if (signal) signal.addEventListener('abort', onParentAbort, { once: true });
    try {
      await fetch(`${base}/api/tags`, { signal: inner.signal });
      return { url: `${base}/v1`, detected: true };
    } catch {
      /* 尝试下一候选 */
    } finally {
      clearTimeout(t);
      if (signal) signal.removeEventListener('abort', onParentAbort);
    }
  }
  return fallback;
}
