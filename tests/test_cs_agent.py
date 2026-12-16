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
    MAX_MESSAGE_LENGTH, validate_message, describe_error,  # (추가) 입력 검사·오류 안내 단위 테스트용
)
import openai  # (추가) 오류 종류별 안내 테스트에서 OpenAI 예외 종류를 흉내 내기 위해 사용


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


def test_clean_removes_promise_without_notice():
    # (추가) 배송·계정 답변(확정 안내 없음, 승인 단계 없음): 실제로 하지 않는 약속 문장은 지우고 FAQ 안내는 남김
    faq = "결제 후 출고는 영업일 기준 1~3일 이내 진행됩니다."
    llm = f"주문하신 상품의 배송 상태를 확인해보겠습니다. {faq} 추가 문의가 있으시면 상담원에게 연결해 드리겠습니다."
    assert clean_supplement(llm, "", None) == faq


# ───────────── (추가) 입력 검사·오류 안내 단위 테스트 (API 불필요) ─────────────
def test_validate_message():
    assert validate_message("") == "문의 내용을 입력하세요."            # 빈 입력
    assert validate_message("   \n ") == "문의 내용을 입력하세요."      # 공백만
    assert validate_message(None) == "문의 내용을 입력하세요."          # 값 없음
    assert validate_message("가" * MAX_MESSAGE_LENGTH) is None                                  # 정확히 제한 글자 수(200자)는 통과
    assert f"{MAX_MESSAGE_LENGTH}자 이내" in validate_message("가" * (MAX_MESSAGE_LENGTH + 1))  # 제한보다 1자 많으면(201자) 거부
    assert validate_message("ORD-1002 환불하고 싶어요.") is None        # 정상 문의


def make_error(cls, code=None):
    """OpenAI 예외는 실제 HTTP 응답이 있어야 만들 수 있으므로, 생성 절차를 건너뛰고 종류만 흉내 냄."""
    e = cls.__new__(cls)
    e.code = code  # 크레딧 부족 구분용 오류 코드
    return e


def test_describe_error_by_type():
    assert "API 키" in describe_error(make_error(openai.AuthenticationError))         # 인증 실패
    assert "크레딧" in describe_error(make_error(openai.RateLimitError, "insufficient_quota"))  # 크레딧 부족
    assert "잠시 후" in describe_error(make_error(openai.RateLimitError))              # 요청 한도 초과
    assert "시간이 초과" in describe_error(make_error(openai.APITimeoutError))        # 시간 초과
    assert "연결할 수 없습니다" in describe_error(make_error(openai.APIConnectionError))  # 연결 실패


def test_describe_error_hides_raw_message():
    # 그 밖의 오류는 원문(비밀값이 섞일 수 있음) 대신 오류 종류 이름만 보여 줌
    msg = describe_error(RuntimeError("secret-detail-123"))
    assert "RuntimeError" in msg and "secret-detail-123" not in msg


def test_start_rejects_empty_message():
    # 그래프 실행 전에 막히므로 graph가 없어도(None) 되고 API도 호출하지 않음
    with pytest.raises(ValueError):
        start_cs_graph(None, "   ")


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


def test_refund_without_order_id(graph):
    # (추가) 요구 사항의 예시 문의: 주문번호가 없으면 승인 대기 없이 주문번호를 요청
    _, out = start_cs_graph(graph, "구매한 상품을 환불하고 싶습니다.")
    assert out["intent"] == "refund_request"
    assert out["refund_decision"] == "NEED_ORDER_ID"
    assert "__interrupt__" not in out
    assert "주문번호" in out["final_response"]


def test_hitl_escalation_approved(graph):
    tid, out = start_cs_graph(graph, "상담원 연결해 주세요.")
    assert "__interrupt__" in out
    assert resume_cs_graph(graph, tid, "APPROVED")["approval_decision"] == "APPROVED"


def test_hitl_refund_exception_rejected(graph):
    tid, out = start_cs_graph(graph, "ORD-1003 환불 가능할까요?")
    assert "__interrupt__" in out
    assert resume_cs_graph(graph, tid, "REJECTED")["approval_decision"] == "REJECTED"
