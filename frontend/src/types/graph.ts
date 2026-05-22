import type { Paper } from './index';

export type GraphEntityType =
  | 'Method'
  | 'Dataset'
  | 'Task'
  | 'Metric'
  | 'Institution'
  | 'Concept';

export interface GraphNode {
  id: string;
  name: string;
  aliases?: string[];
  type: GraphEntityType;
  importance_score: number;
  description?: string;
  paper_count: number;
  paper_ids: string[];
  x?: number;
  y?: number;
  vx?: number;
  vy?: number;
  fx?: number | null;
  fy?: number | null;
}

export interface GraphLink {
  id: string;
  source: string | GraphNode;
  target: string | GraphNode;
  source_name?: string;
  target_name?: string;
  relation_type: string;
  weight: number;
  evidence: string[];
  paper_count: number;
  paper_ids?: string[];
}

export interface GraphData {
  nodes: GraphNode[];
  links: GraphLink[];
  stats: {
    total_nodes: number;
    total_links: number;
    filtered_nodes: number;
    filtered_links: number;
  };
}

export interface EntityDetail {
  entity: GraphNode;
  relations: GraphLink[];
  papers: Paper[];
}
