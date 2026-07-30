// 主题（领域）管理 REST 客户端。
import { axiosInstance } from './transport';

export interface Topic {
  id: string;
  name: string;
  slug: string;
  description: string;
  color: string;
  is_auto: boolean;
  paper_count: number;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface TopicCreateInput {
  name: string;
  description?: string;
  color?: string;
  is_auto?: boolean;
}

export interface TopicUpdateInput {
  name?: string;
  description?: string;
  color?: string;
  is_auto?: boolean;
}

export interface PaperOfTopic {
  paper_id: string;
  title: string;
  status: string;
  relevance_to_topic: number;
  classification_source: string;
  paper_relevance_score?: number | null;
}

export interface TopicOfPaper {
  topic_id: string;
  name: string;
  slug: string;
  color: string;
  is_auto: boolean;
  relevance: number;
  source: string;
}

function normalize(raw: Record<string, unknown>): Topic {
  return {
    id: String(raw.id ?? ''),
    name: String(raw.name ?? ''),
    slug: String(raw.slug ?? ''),
    description: String(raw.description ?? ''),
    color: String(raw.color ?? '999999'),
    is_auto: Boolean(raw.is_auto),
    paper_count: Number(raw.paper_count ?? 0),
    created_at: raw.created_at != null ? String(raw.created_at) : null,
    updated_at: raw.updated_at != null ? String(raw.updated_at) : null,
  };
}

export const topicApi = {
  async list(params?: { is_auto?: boolean }): Promise<Topic[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      '/api/topics',
      { params },
    );
    return (data.items || []).map(normalize);
  },

  async get(id: string): Promise<Topic> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/topics/${encodeURIComponent(id)}`,
    );
    return normalize(data);
  },

  async create(input: TopicCreateInput): Promise<Topic> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/topics',
      input,
    );
    return normalize(data);
  },

  async update(id: string, patch: TopicUpdateInput): Promise<Topic> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/topics/${encodeURIComponent(id)}`,
      patch,
    );
    return normalize(data);
  },

  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/topics/${encodeURIComponent(id)}`);
  },

  async assignPapers(
    topicId: string,
    paperIds: string[],
    opts?: { source?: string; relevance?: number },
  ): Promise<Topic> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/topics/${encodeURIComponent(topicId)}/assign`,
      { paper_ids: paperIds, source: opts?.source ?? 'user', relevance: opts?.relevance ?? 1.0 },
    );
    return normalize(data);
  },

  async unassignPapers(topicId: string, paperIds: string[]): Promise<Topic> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      `/api/topics/${encodeURIComponent(topicId)}/unassign`,
      { paper_ids: paperIds },
    );
    return normalize(data);
  },

  async listTopicPapers(topicId: string, limit = 100): Promise<PaperOfTopic[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      `/api/topics/${encodeURIComponent(topicId)}/papers`,
      { params: { limit } },
    );
    return (data.items || []).map((x) => ({
      paper_id: String(x.paper_id ?? ''),
      title: String(x.title ?? ''),
      status: String(x.status ?? ''),
      relevance_to_topic: Number(x.relevance_to_topic ?? 0),
      classification_source: String(x.classification_source ?? ''),
      paper_relevance_score:
        x.paper_relevance_score != null && x.paper_relevance_score !== ''
          ? Number(x.paper_relevance_score)
          : null,
    }));
  },

  async listTopicsForPaper(paperId: string): Promise<TopicOfPaper[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[] }>(
      `/api/topics/_by-paper/${encodeURIComponent(paperId)}`,
    );
    return (data.items || []).map((x) => ({
      topic_id: String(x.topic_id ?? ''),
      name: String(x.name ?? ''),
      slug: String(x.slug ?? ''),
      color: String(x.color ?? '999999'),
      is_auto: Boolean(x.is_auto),
      relevance: Number(x.relevance ?? 1),
      source: String(x.source ?? ''),
    }));
  },

  async merge(sourceId: string, targetId: string): Promise<Topic> {
    const { data } = await axiosInstance.post<Record<string, unknown>>(
      '/api/topics/merge',
      { source_id: sourceId, target_id: targetId },
    );
    return normalize(data);
  },
};
