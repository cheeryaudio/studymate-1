// 长期记忆 REST 客户端。
import { axiosInstance } from './transport';

export type MemoryKind = 'fact' | 'preference' | 'goal' | 'note';

export interface Memory {
  id: string;
  kind: MemoryKind;
  content: string;
  tags: string[];
  pinned: boolean;
  confidence: number;
  source_conversation_id?: string | null;
  vectorized: boolean;
  last_used_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface MemoryListParams {
  kind?: MemoryKind;
  pinned_only?: boolean;
  search?: string;
  limit?: number;
}

export interface MemoryCreateInput {
  content: string;
  kind?: MemoryKind;
  tags?: string[];
  pinned?: boolean;
  confidence?: number;
}

export interface MemoryUpdateInput {
  content?: string;
  kind?: MemoryKind;
  tags?: string[];
  pinned?: boolean;
  confidence?: number;
}

function normalize(raw: Record<string, unknown>): Memory {
  return {
    id: String(raw.id),
    kind: (raw.kind as MemoryKind) || 'note',
    content: String(raw.content ?? ''),
    tags: Array.isArray(raw.tags) ? (raw.tags as unknown[]).map(String) : [],
    pinned: Boolean(raw.pinned),
    confidence:
      raw.confidence != null && raw.confidence !== '' ? Number(raw.confidence) : 0.8,
    source_conversation_id:
      raw.source_conversation_id != null ? String(raw.source_conversation_id) : null,
    vectorized: Boolean(raw.vectorized),
    last_used_at: raw.last_used_at != null ? String(raw.last_used_at) : null,
    created_at: raw.created_at != null ? String(raw.created_at) : null,
    updated_at: raw.updated_at != null ? String(raw.updated_at) : null,
  };
}

export const memoryApi = {
  async list(params: MemoryListParams = {}): Promise<Memory[]> {
    const { data } = await axiosInstance.get<{
      items: Record<string, unknown>[];
      total: number;
    }>('/api/memories', { params });
    return (data.items || []).map((x) => normalize(x));
  },

  async create(input: MemoryCreateInput): Promise<Memory> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/memories',
      input,
    );
    return normalize(data);
  },

  async update(id: string, patch: MemoryUpdateInput): Promise<Memory> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/memories/${encodeURIComponent(id)}`,
      patch,
    );
    return normalize(data);
  },

  async togglePin(id: string, pinned: boolean): Promise<Memory> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/memories/${encodeURIComponent(id)}/pin`,
      null,
      { params: { pinned } },
    );
    return normalize(data);
  },

  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/memories/${encodeURIComponent(id)}`);
  },
};
