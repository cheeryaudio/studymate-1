# 会话标题生成测试。
from app.chat.conversation_title import (
    fallback_title_from_message,
    is_placeholder_conversation_title,
    sanitize_conversation_title,
)


def test_placeholder_titles() -> None:
    assert is_placeholder_conversation_title("新会话")
    assert is_placeholder_conversation_title("新对话")
    assert is_placeholder_conversation_title("")
    assert is_placeholder_conversation_title(None)
    assert not is_placeholder_conversation_title("RAG 检索策略")


def test_fallback_title_from_message() -> None:
    long_q = "请帮我分析文献库里关于 " + "大模型 " * 20 + "的内容"
    t = fallback_title_from_message(long_q)
    assert len(t) <= 48
    assert t.endswith("…")
    assert fallback_title_from_message("  代谢组学\n第二行") == "代谢组学"


def test_sanitize_conversation_title() -> None:
    assert sanitize_conversation_title("「测试标题」") == "测试标题"
    assert sanitize_conversation_title('"hello"') == "hello"
