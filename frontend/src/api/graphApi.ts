import { axiosInstance } from './client';
import type { EntityDetail, GraphData, GraphLink, GraphNode, TaskCreateResponse } from '../types';

export const graphApi = {
  async getData(params: {
    paper_id?: string;
    min_importance?: number;
    entity_types?: string;
  }): Promise<GraphData> {
    const { data } = await axiosInstance.get<GraphData>('/api/graph/data', { params });
    return data;
  },

  async extractPaper(paper_id: string): Promise<TaskCreateResponse> {
    const { data } = await axiosInstance.post<TaskCreateResponse>(
      `/api/graph/extract/${encodeURIComponent(paper_id)}`,
    );
    return data;
  },

  async extractAll(): Promise<{ triggered: number; paper_ids: string[] }> {
    const { data } = await axiosInstance.post<{ triggered: number; paper_ids: string[] }>(
      '/api/graph/extract-all',
    );
    return data;
  },

  async deleteEntity(entity_id: string): Promise<{ success: boolean }> {
    const { data } = await axiosInstance.delete<{ success: boolean }>(
      `/api/graph/entity/${encodeURIComponent(entity_id)}`,
    );
    return data;
  },

  async updateEntity(
    entity_id: string,
    body: { name?: string; aliases?: string[]; description?: string },
  ): Promise<GraphNode> {
    const { data } = await axiosInstance.patch<GraphNode>(
      `/api/graph/entity/${encodeURIComponent(entity_id)}`,
      body,
    );
    return data;
  },

  async createRelation(body: {
    source_id: string;
    target_id: string;
    relation_type: string;
    weight: number;
  }): Promise<GraphLink> {
    const { data } = await axiosInstance.post<GraphLink>('/api/graph/relation', body);
    return data;
  },

  async getEntityDetail(entity_id: string): Promise<EntityDetail> {
    const { data } = await axiosInstance.get<EntityDetail>(
      `/api/graph/entity/${encodeURIComponent(entity_id)}`,
    );
    return data;
  },
};
