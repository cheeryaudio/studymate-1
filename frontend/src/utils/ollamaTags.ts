/**
 * 从浏览器直连 Ollama：将 OpenAI 兼容根（…/v1）转为 /api/tags 根地址。
 * 例：http://192.168.1.100:11434/v1 → http://192.168.1.100:11434/api/tags
 */
export function ollamaTagsUrlFromApiBase(apiBase: string): string {
  const raw = (apiBase || '').trim() || 'http://localhost:11434/v1';
  let origin = raw.replace(/\/v1\/?$/i, '');
  if (!origin) origin = 'http://localhost:11434';
  origin = origin.replace(/\/$/, '');
  return `${origin}/api/tags`;
}

export async function fetchOllamaModelNames(apiBase: string): Promise<string[]> {
  const url = ollamaTagsUrlFromApiBase(apiBase);
  const r = await fetch(url);
  if (!r.ok) {
    throw new Error(`HTTP ${r.status}`);
  }
  const j = (await r.json()) as { models?: { name?: string }[] };
  const arr = j.models;
  if (!Array.isArray(arr)) return [];
  return arr.map((m) => (m && m.name ? String(m.name) : '')).filter(Boolean);
}
