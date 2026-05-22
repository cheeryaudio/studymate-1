// 从文献库跳转到对话时的预填指令。
import type { ChatMode, Paper } from '../types';

export function librarySearchChatPrompt(query: string): string {
  const q = query.trim();
  if (q) {
    return `请在我的文献库中检索与「${q}」相关的论文，并总结主要发现与可继续深入的问题。`;
  }
  return '请概括我的文献库：主要研究方向、代表性论文，以及尚未向量化或待处理的篇数。';
}

export function paperChatPrompt(paper: Paper): { message: string; mode: ChatMode } {
  const title = (paper.title || '').trim() || '(无标题)';
  const id = paper.id;

  switch (paper.status) {
    case 'vectorized':
      return {
        message: `请基于文献库全文检索，分析论文《${title}》（paper_id: ${id}）的主要贡献、方法、实验与局限。`,
        mode: 'agent',
      };
    case 'pending_review':
      return {
        message: `文献《${title}》（paper_id: ${id}）处于待审状态。请根据摘要与元数据说明是否值得入库及理由。`,
        mode: 'ask',
      };
    case 'pending_vectorize':
      return {
        message: `文献《${title}》（paper_id: ${id}）已分析待向量化。请简述其核心内容，并提醒我还需完成向量化才能全文检索。`,
        mode: 'ask',
      };
    case 'found':
    case 'downloaded':
      return {
        message: `文献《${title}》（paper_id: ${id}）尚未完成分析入库。请根据已有元数据/摘要说明其价值，并建议下一步（下载、分析或入库）。`,
        mode: 'ask',
      };
    case 'rejected':
      return {
        message: `文献《${title}》（paper_id: ${id}）曾被拒绝。请根据摘要说明可能原因，并判断是否值得重新分析入库。`,
        mode: 'ask',
      };
    default:
      return {
        message: `请查看文献《${title}》（paper_id: ${id}，状态: ${paper.status}）的当前进度，并给出建议的下一步操作。`,
        mode: 'ask',
      };
  }
}
