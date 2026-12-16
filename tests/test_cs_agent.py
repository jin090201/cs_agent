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
    clean_supplement,  # (추가) 보충 설명 정리 함수 단위 테스트용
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


# ───────────── (추가) 보충 설명 정리 단위 테스트 (API 불필요) ─────────────
# 확정 안내 예시: ORD-1003 판정 사유 + 승인/반려 결과 문장
NOTICE_APPROVED = "수령 후 10일이 지났습니다(7일 초과). 예외 처리는 담당자 승인이 필요합니다. 담당자 승인이 완료되어 요청이 접수되었습니다."
NOTICE_REJECTED = "수령 후 10일이 지났습니다(7일 초과). 예외 처리는 담당자 승인이 필요합니다. 담당자 검토 결과 요청하신 처리는 어렵습니다."


def test_clean_removes_restated_outcome():
    # 승인 후: 결과를 다른 말로 되풀이한 문장은 지우고, FAQ 정보 문장은 남김
    # (실제로 나온 표현: '승인되어 접수', '승인되어 처리될 예정', '승인되었으므로 … 진행될 예정')
    llm = ("환불 요청이 승인되어 접수되었습니다. 환불 요청이 승인되어 처리될 예정입니다. "
           "환불 요청이 승인되었으므로, 환불 절차가 진행될 예정입니다. "
           "환불금은 반품 검수 완료 후 영업일 기준 2~3일 이내 환원됩니다.")
    assert clean_supplement(llm, NOTICE_APPROVED, "APPROVED") == "환불금은 반품 검수 완료 후 영업일 기준 2~3일 이내 환원됩니다."


def test_clean_keeps_escalation_faq_after_approval():
    # 상담원 연결 승인 후: '처리'와 '승인 절차'가 들어 있어도 운영시간 FAQ(FAQ-20) 문장은 남김
    notice = "상담원 연결 요청이 승인되어 접수되었습니다."
    llm = "상담원 연결 및 민원·예외 처리는 평일 09:00~18:00 운영되며 담당자 승인 절차를 거칩니다."
    assert clean_supplement(llm, notice, "APPROVED") == llm


def test_clean_removes_connect_promise_before_approval():
    # 승인 단계가 없는 건(예: ELIGIBLE): '연결해 드리겠습니다' 같은 실행 약속은 지움
    llm = "주문하신 기계식 키보드는 환불이 가능합니다. 추가적인 문의가 필요하시면 상담원에게 연결해 드리겠습니다."
    notice = "수령 후 7일 이내 미개봉 상품이라 환불 가능합니다."
    assert clean_supplement(llm, notice, None) == "주문하신 기계식 키보드는 환불이 가능합니다."


def test_clean_keeps_faq_info_after_rejection():
    # 반려 후: '승인'이 들어 있어도 결과 되풀이가 아닌 FAQ 정보 문장은 남김
    llm = "환불 요청은 수령 후 7일 이내에 가능하며, 이후에는 담당자 승인이 필요합니다."
    assert clean_supplement(llm, NOTICE_REJECTED, "REJECTED") == llm


def test_clean_drops_none_marker():
    # 보충할 내용이 없을 때 LLM이 쓰는 '없음'은 빈 문자열로 정리
    assert clean_supplement("없음", NOTICE_APPROVED, "APPROVED") == ""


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
