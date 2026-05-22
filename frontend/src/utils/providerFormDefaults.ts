/**
 * 设置页供应商切换时的默认 Base URL / 模型（与后端 provider_table 对齐；OpenAI 显式填 /v1 便于表单展示）。
 */
export const DEFAULT_BASE_LLM_EMBED: Record<string, string> = {
  openai: 'https://api.openai.com/v1',
  azure_openai: '',
  anthropic: 'https://api.anthropic.com/v1',
  gemini: 'https://generativelanguage.googleapis.com/v1beta/openai/',
  deepseek: 'https://api.deepseek.com/v1',
  moonshot: 'https://api.moonshot.cn/v1',
  zhipu: 'https://open.bigmodel.cn/api/paas/v4/',
  qwen: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
  siliconflow: 'https://api.siliconflow.cn/v1',
  minimax: 'https://api.minimax.io/v1',
  mistral: 'https://api.mistral.ai/v1',
  groq: 'https://api.groq.com/openai/v1',
  xai: 'https://api.x.ai/v1',
  together: 'https://api.together.xyz/v1',
  fireworks: 'https://api.fireworks.ai/inference/v1',
  openrouter: 'https://openrouter.ai/api/v1',
  perplexity: 'https://api.perplexity.ai',
  ollama: 'http://localhost:11434/v1',
  custom: '',
};

export function defaultBaseForLlmEmbed(provider: string): string {
  return DEFAULT_BASE_LLM_EMBED[provider.toLowerCase()] ?? '';
}

export function defaultModelLlm(provider: string): string {
  const p = provider.toLowerCase();
  if (p === 'openai') return 'gpt-4o';
  if (p === 'deepseek') return 'deepseek-chat';
  if (p === 'ollama') return 'llama3';
  if (p === 'custom') return '';
  return '';
}

export function defaultModelEmbed(provider: string): string {
  const p = provider.toLowerCase();
  if (p === 'openai') return 'text-embedding-3-small';
  if (p === 'ollama') return 'nomic-embed-text';
  if (p === 'custom') return '';
  return '';
}

/** Rerank 固定模型下拉（与后端默认模型一致） */
export const RERANK_MODEL_OPTIONS: Record<string, string[]> = {
  cohere: ['rerank-multilingual-v3.0', 'rerank-english-v3.0', 'rerank-multilingual-v2.0'],
  jina: ['jina-reranker-v2-base-multilingual', 'jina-reranker-v1-base-en'],
  voyageai: ['rerank-2', 'rerank-2-lite'],
  siliconflow: ['BAAI/bge-reranker-v2-m3', 'BAAI/bge-reranker-v2-gemma', 'Pro/BAAI/bge-reranker-v2-m3'],
};

export function fixedRerankModelChoices(provider: string): string[] | null {
  const arr = RERANK_MODEL_OPTIONS[provider.toLowerCase()];
  return arr?.length ? arr : null;
}

export function defaultBaseForRerank(provider: string): string {
  const p = provider.toLowerCase();
  if (p === 'siliconflow') return 'https://api.siliconflow.cn/v1';
  if (p === 'ollama') return 'http://localhost:11434';
  return '';
}

export function defaultModelRerank(provider: string): string {
  const p = provider.toLowerCase();
  if (p === 'none') return 'none';
  if (p === 'cohere') return 'rerank-multilingual-v3.0';
  if (p === 'jina') return 'jina-reranker-v2-base-multilingual';
  if (p === 'voyageai') return 'rerank-2';
  if (p === 'siliconflow') return 'BAAI/bge-reranker-v2-m3';
  if (p === 'ollama') return 'llama3';
  if (p === 'custom') return '';
  if (p === 'local') return '';
  return '';
}
