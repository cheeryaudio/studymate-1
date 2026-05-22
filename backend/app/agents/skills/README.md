# Agent 预设技能（SKILL.md）

每个子目录一条技能；修改后重启后端。`patterns` 仅用 `|` 分隔多条正则。

## 常用说法 → 技能

| 技能 ID | 你会怎么说 | 固定流程 |
|---------|------------|----------|
| `check-local-library` | 库里有没有 XX、本地有没有相关论文 | 本地检索 → RAG 回答 |
| `library-overview` | 文献库多少篇、库统计 | 库概览 |
| `summarize-library` | 总结/盘点文献库、库里有什么方向 | 概览 → 摘要 → RAG 归纳 |
| `library-rag-only` | 根据库内文献回答、结合已下载论文 | RAG 问答 |
| `compare-library` | 对比/比较库内几篇方法 | 检索 → 对比式 RAG |
| `list-local-papers` | 列出库里和 XX 相关的论文 | 本地列表 |
| `research-angles` | 研究方向、实验设计、选题 | 研究切入点 |
| `analyze-paper` | 分析/精读某主题最相关的一篇 | 找 1 篇 → 分析 |
| `external-search` | 外网搜 N 篇论文下载 | 外网候选 |
| `confirm-downloads` | 确认下载 | 确认候选 |
| `full-search-pipeline` | 检索并下载分析、一条龙 | 全自动流水线 |
| `task-status` | 任务进度、后台执行情况 | 任务列表 |
| `vectorize-next` | 向量化下一篇 | 列 1 篇 → ingest |
| `ingest-pending` | 批量向量化（引导） | 多步需确认 |
| `knowledge-graph` | 抽取某主题文献的图谱 | 找 1 篇 → 抽图谱 |
| `knowledge-graph-all` | 全库图谱 | 全库后台任务 |
| `queue-download` | 带 paper_id 的下载 | 按 ID 排队 |

## 新增技能

复制任一目录取名新目录，编辑 `SKILL.md` frontmatter：

- `triggers`：逗号分隔关键词
- `playbook`：单行 JSON 工具数组
- `priority`：越大越优先（确认下载建议 ≥30）

占位符：`$user_message`、`$topic`、`$prev.papers[0].paper_id`
