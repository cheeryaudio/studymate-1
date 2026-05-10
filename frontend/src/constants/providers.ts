/** 与后端 app/provider_table.py 的 LLM_PROVIDER_IDS 保持一致 */
export const OPENAI_COMPAT_LLM_IDS = [
  'openai',
  'azure_openai',
  'anthropic',
  'gemini',
  'deepseek',
  'moonshot',
  'zhipu',
  'qwen',
  'siliconflow',
  'minimax',
  'mistral',
  'groq',
  'xai',
  'together',
  'fireworks',
  'openrouter',
  'perplexity',
  'ollama',
  'custom',
] as const;

export type ConnectionMode = 'official_api' | 'custom_gateway';

/** 设置页「模型名」占位提示（示例名，以各厂商文档为准） */
export const LLM_MODEL_PLACEHOLDERS: Record<string, string> = {
  openai: 'gpt-4o',
  azure_openai: 'gpt-4o（部署名）',
  anthropic: 'claude-sonnet-4-20250514',
  gemini: 'gemini-2.0-flash',
  deepseek: 'deepseek-chat',
  moonshot: 'kimi-k2-0711-preview',
  zhipu: 'glm-4-plus',
  qwen: 'qwen-plus',
  siliconflow: 'Qwen/Qwen2.5-7B-Instruct',
  minimax: 'MiniMax-M2',
  mistral: 'mistral-large-latest',
  groq: 'llama-3.3-70b-versatile',
  xai: 'grok-2-latest',
  together: 'meta-llama/Llama-3.3-70B-Instruct-Turbo',
  fireworks: 'accounts/fireworks/models/llama-v3p3-70b-instruct',
  openrouter: 'openai/gpt-4o',
  perplexity: 'sonar',
  ollama: 'llama3',
  custom: '自定义模型 ID',
};

export const EMBED_MODEL_PLACEHOLDERS: Record<string, string> = {
  openai: 'text-embedding-3-small',
  azure_openai: 'text-embedding-3-small（部署名）',
  anthropic: '（Anthropic 兼容层以厂商文档为准）',
  gemini: 'text-embedding-004',
  deepseek: 'deepseek-chat',
  moonshot: 'moonshot-v1-embedding-128',
  zhipu: 'embedding-3',
  qwen: 'text-embedding-v4',
  siliconflow: 'BAAI/bge-m3',
  minimax: 'em-01',
  mistral: 'mistral-embed',
  groq: '（若不支持请换供应商或填自定义 Base）',
  xai: '（以 xAI 文档为准）',
  together: 'togethercomputer/m2-bert-80M-8k-retrieval',
  fireworks: 'nomic-ai/nomic-embed-text-v1.5',
  openrouter: 'openai/text-embedding-3-small',
  perplexity: '（以 Perplexity 文档为准）',
  ollama: 'nomic-embed-text',
  custom: '自定义嵌入模型',
};

export const CONNECTION_MODE_OPTIONS: { value: ConnectionMode; label: string; hint: string }[] = [
  {
    value: 'official_api',
    label: '官方 API（按量计费）',
    hint:
      '使用各厂商文档中的 OpenAI 兼容根地址；OpenAI / DeepSeek 等可留空 Base URL。与 ChatGPT/Codex 订阅套餐不是同一套计费。',
  },
  {
    value: 'custom_gateway',
    label: '自定义网关 / Token 套餐',
    hint:
      '仅使用下方 Base URL（企业聚合、Token 套餐中转等）。须填写完整根地址。ChatGPT 订阅本身不提供本应用可用的标准 API Key。',
  },
];
