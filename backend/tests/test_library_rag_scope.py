# RAG 单篇限定：paper_id 解析与来源排序
from app.rag.library_helpers import (
    extract_focus_paper_id,
    extract_rag_search_query,
    order_rag_rows,
)

_SAMPLE_ID = "550e8400-e29b-41d4-a716-446655440000"


def test_extract_focus_paper_id_from_paren_form():
    msg = f"请分析《测试论文》（paper_id: {_SAMPLE_ID}）里提到的抗菌肽。"
    assert extract_focus_paper_id(msg) == _SAMPLE_ID


def test_extract_focus_paper_id_plain():
    msg = f"paper_id: {_SAMPLE_ID} 总结方法"
    assert extract_focus_paper_id(msg) == _SAMPLE_ID


def test_extract_rag_search_query_strips_paper_id():
    msg = f"《抗菌肽研究》（paper_id: {_SAMPLE_ID}）讲了哪些抗菌肽？"
    q = extract_rag_search_query(msg, focus_paper_id=_SAMPLE_ID)
    assert _SAMPLE_ID not in q
    assert "paper_id" not in q.lower()
    assert "抗菌肽" in q


def test_order_rag_rows_pins_focus_paper():
    other = "11111111-1111-1111-1111-111111111111"
    rows = [
        {"paper_id": other, "score": 0.9, "text": "b"},
        {"paper_id": _SAMPLE_ID, "score": 0.1, "text": "a"},
    ]
    ordered = order_rag_rows(rows, _SAMPLE_ID)
    assert ordered[0]["paper_id"] == _SAMPLE_ID
