"""领域服务层。

为什么存在：改造前 `app/api/*.py` 里有 167 处直接 ORM 查询，业务逻辑住在 HTTP
处理函数里；结果是 **agent 层反向 import HTTP 层的私有函数**——
`agent_executor.py` 有 16 处 `from app.api.xxx import _private`，
`orchestrator.py` 甚至 `from app.api.chat import _filter_papers_by_relevance`。

这是典型的依赖倒置失败：api（交付层）本该依赖 service（领域层），实际反过来。
后果不是"不好看"，而是 agent 与 UI 走的其实是同一份藏在 route handler 里的逻辑，
任何一边改动都会静默影响另一边，且无法单独测试。

规则：service 只依赖 models / rag / providers / utils，**绝不 import app.api**。
"""
