"""
테스트 구성
- 단위 테스트: LLM/API 없이 실행 (DB·환불 규칙·데이터 건수)
- 통합 테스트: OPENAI_API_KEY가 있을 때만 실행 (의도 분류·RAG·HITL)
"""
import os
import pytest

from agent_core import (
    ORDERS, FAQS, init_db, fetch_order, judge_refund,
    build_cs_graph, start_cs_graph, resume_cs_graph,
)


# ───────────── 단위 테스트 (API 불필요) ─────────────
@pytest.fixture()
def db(tmp_path):
    """테스트마다 임시 DB를 만들어 실제 cs_orders.db와 분리."""
    path = tmp_path / "test_orders.db"
    init_db(path)
    return path


def test_data_counts(db):
    assert len(ORDERS) == 10
    assert len(FAQS) == 20
    assert fetch_order("ORD-1001", db)["status"] == "배송중"


@pytest.mark.parametrize("order_id, expected", [
    ("ORD-1002", "ELIGIBLE"),               # 배송완료 2일, 미개봉
    ("ORD-1009", "ELIGIBLE"),               # 배송완료 1일, 미개봉
    ("ORD-1003", "NEED_APPROVAL"),          # 10일 경과
    ("ORD-1008", "NEED_APPROVAL"),          # 14일 경과
    ("ORD-1004", "NEED_APPROVAL"),          # 개봉
    ("ORD-1005", "CANCEL_NOW"),             # 상품준비중
    ("ORD-1001", "RETURN_AFTER_DELIVERY"),  # 배송중
    ("ORD-1007", "RETURN_AFTER_DELIVERY"),  # 배송지연
    ("ORD-1010", "ALREADY_CANCELED"),       # 취소완료
])
def test_refund_rules(db, order_id, expected):
    assert judge_refund(fetch_order(order_id, db))["decision"] == expected


def test_unknown_order(db):
    assert fetch_order("ORD-9999", db) is None
    assert judge_refund(None)["decision"] == "NOT_FOUND"


def test_sql_injection_is_harmless(db):
    # 바인딩 처리 덕분에 이상한 문자열도 그냥 '없음'으로 처리됨
    assert fetch_order("ORD-1001' OR '1'='1", db) is None


# ───────────── 통합 테스트 (OpenAI 호출) ─────────────
@pytest.fixture(scope="module")
def graph():
    if not os.getenv("OPENAI_API_KEY"):
        pytest.skip("OPENAI_API_KEY 없음: 통합 테스트 건너뜀")
    return build_cs_graph()


def test_delivery(graph):
    _, out = start_cs_graph(graph, "ORD-1007 배송 언제 되나요?")
    assert out["intent"] == "delivery_inquiry"
    assert out["final_response"]


def test_account_faq(graph):
    _, out = start_cs_graph(graph, "회원 탈퇴는 어떻게 하나요?")
    assert out["intent"] == "account_policy"
    assert out["final_response"]


def test_refund_eligible_no_interrupt(graph):
    _, out = start_cs_graph(graph, "ORD-1002 환불하고 싶어요.")
    assert out["refund_decision"] == "ELIGIBLE"
    assert "__interrupt__" not in out
    assert out["final_response"]


def test_already_canceled_no_interrupt(graph):
    _, out = start_cs_graph(graph, "ORD-1010 환불해 주세요.")
    assert out["refund_decision"] == "ALREADY_CANCELED"
    assert "__interrupt__" not in out  # 안내만, 승인 없음


def test_hitl_escalation_approved(graph):
    tid, out = start_cs_graph(graph, "상담원 연결해 주세요.")
    assert "__interrupt__" in out
    assert resume_cs_graph(graph, tid, "APPROVED")["approval_decision"] == "APPROVED"


def test_hitl_refund_exception_rejected(graph):
    tid, out = start_cs_graph(graph, "ORD-1003 환불 가능할까요?")
    assert "__interrupt__" in out
    assert resume_cs_graph(graph, tid, "REJECTED")["approval_decision"] == "REJECTED"
