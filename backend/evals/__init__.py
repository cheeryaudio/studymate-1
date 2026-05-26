"""Agent 行为回归测试集。

跑法（在 backend 容器内）:
    python -m evals

或在仓库根目录:
    backend/scripts/run_evals.sh

每个 case 通过 HTTP 打真实 backend (黑盒)，断言 SSE 流中的事件 + 最终文本。
不依赖 LLM-as-judge，跑得快且确定性高。
"""
