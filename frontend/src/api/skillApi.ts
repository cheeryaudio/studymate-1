// Skill 管理 REST 客户端。
import { axiosInstance } from './transport';

export type SkillSource = 'builtin' | 'user';
export type FinishFrom = 'last_tool' | 'compose' | 'template' | 'llm_once';

export interface PlaybookStep {
  tool: string;
  args: Record<string, unknown>;
}

export interface Skill {
  skill_id: string;
  name: string;
  description: string;
  triggers: string[];
  patterns: string[];
  priority: number;
  playbook: PlaybookStep[];
  finish_from: FinishFrom;
  finish_template: string;
  body: string;
  raw_markdown: string;
  source: SkillSource;
}

export interface SkillUpsertInput {
  skill_id: string;
  name: string;
  description?: string;
  triggers?: string[];
  patterns?: string[];
  priority?: number;
  playbook?: PlaybookStep[];
  finish_from?: FinishFrom;
  finish_template?: string;
  body?: string;
}

function normalize(raw: Record<string, unknown>): Skill {
  return {
    skill_id: String(raw.skill_id ?? ''),
    name: String(raw.name ?? ''),
    description: String(raw.description ?? ''),
    triggers: Array.isArray(raw.triggers) ? (raw.triggers as unknown[]).map(String) : [],
    patterns: Array.isArray(raw.patterns) ? (raw.patterns as unknown[]).map(String) : [],
    priority: Number(raw.priority ?? 0),
    playbook: Array.isArray(raw.playbook)
      ? (raw.playbook as Record<string, unknown>[]).map((p) => ({
          tool: String(p.tool ?? ''),
          args: (p.args as Record<string, unknown>) ?? {},
        }))
      : [],
    finish_from: (raw.finish_from as FinishFrom) || 'llm_once',
    finish_template: String(raw.finish_template ?? ''),
    body: String(raw.body ?? ''),
    raw_markdown: String(raw.raw_markdown ?? ''),
    source: (raw.source as SkillSource) || 'builtin',
  };
}

export const skillApi = {
  async list(): Promise<Skill[]> {
    const { data } = await axiosInstance.get<{ items: Record<string, unknown>[]; total: number }>(
      '/api/skills',
    );
    return (data.items || []).map((x) => normalize(x));
  },

  async get(id: string): Promise<Skill> {
    const { data } = await axiosInstance.get<Record<string, unknown>>(
      `/api/skills/${encodeURIComponent(id)}`,
    );
    return normalize(data);
  },

  async create(input: SkillUpsertInput): Promise<Skill> {
    const { data } = await axiosInstance.post<Record<string, unknown>>('/api/skills', input);
    return normalize(data);
  },

  async update(id: string, input: SkillUpsertInput): Promise<Skill> {
    const { data } = await axiosInstance.patch<Record<string, unknown>>(
      `/api/skills/${encodeURIComponent(id)}`,
      input,
    );
    return normalize(data);
  },

  async upsertRaw(id: string, rawMarkdown: string): Promise<Skill> {
    const { data } = await axiosInstance.post<Record<string, unknown>>('/api/skills/raw', {
      skill_id: id,
      raw_markdown: rawMarkdown,
    });
    return normalize(data);
  },

  async remove(id: string): Promise<void> {
    await axiosInstance.delete(`/api/skills/${encodeURIComponent(id)}`);
  },

  async reload(): Promise<{ reloaded: boolean; count: number }> {
    const { data } = await axiosInstance.post<{ reloaded: boolean; count: number }>(
      '/api/skills/reload',
    );
    return data;
  },
};
