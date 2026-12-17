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
    pick_order_id, build_context,  # (추가) 주문번호 선택·답변 정보 조립 단위 테스트용
    next_step_after_intent, next_step_after_lookup,  # (추가) 분기 판단 단위 테스트용
    build_fixed_notice, DELIVERY_ORDER_ID_NOTICE, DELIVERY_NOT_FOUND_NOTICE,  # (추가) 배송 문의 고정 안내 테스트용
    faq_fingerprint, build_approval_request, NOT_FOUND_APPROVED_NOTICE,  # (추가) 리뷰 보완(재색인·승인 요청·없는 주문 승인) 테스트용
    should_skip_supplement,  # (추가) 없는 주문 승인 시 보충 설명 생략 판단 테스트용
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


def test_clean_keeps_faq_policy_sentence():
    # (추가) FAQ-02 원문의 정책 문장('우선 확인합니다')은 약속 문장이 아니므로 지우지 않음
    sent = "2영업일 이상 지연 시 우선 확인합니다."
    assert clean_supplement(f"현재 배송지연 상태입니다. {sent}", "", None) == f"현재 배송지연 상태입니다. {sent}"


# ───────────── (추가) 리뷰 보완 단위 테스트 (API 불필요) ─────────────
def test_faq_fingerprint_changes_with_text():
    # FAQ 문장이 한 글자만 바뀌어도 해시가 달라져야 재색인됨 (개수는 같아도)
    base = faq_fingerprint()
    assert base == faq_fingerprint(FAQS)  # 같은 내용이면 같은 값
    changed = list(FAQS)
    fid, cat, text = changed[0]
    changed[0] = (fid, cat, text + " ")  # 공백 한 칸 추가
    assert len(changed) == len(FAQS)
    assert faq_fingerprint(changed) != base


def test_build_approval_request_reasons():
    # 담당자 화면의 승인 요청 사유가 경우별로 다르고, 문의 유형·판정 코드가 함께 담김
    esc = build_approval_request({"intent": "human_escalation", "user_message": "상담원 연결해 주세요."})
    assert esc["reason"] == "고객이 상담원 연결을 요청했습니다."
    assert esc["intent"] == "human_escalation" and esc["refund_decision"] is None
    nf = build_approval_request({"intent": "refund_request", "refund_decision": "NOT_FOUND"})
    assert "주문 정보를 찾을 수 없어" in nf["reason"] and nf["refund_decision"] == "NOT_FOUND"
    na = build_approval_request({"intent": "refund_request", "refund_decision": "NEED_APPROVAL"})
    assert "환불 정책 예외" in na["reason"]


def test_build_fixed_notice_not_found_approved():
    # 없는 주문을 승인하면 전용 문장, 반려하면 기존 반려 문장
    base = {"intent": "refund_request", "refund_decision": "NOT_FOUND",
            "refund_reason": "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다."}
    approved = build_fixed_notice({**base, "approval_decision": "APPROVED"})
    assert approved.endswith(NOT_FOUND_APPROVED_NOTICE)
    assert "담당자 승인이 완료되어" not in approved  # 일반 환불 승인 문장('담당자 승인이 완료되어 요청이 접수되었습니다.')이 아님
    rejected = build_fixed_notice({**base, "approval_decision": "REJECTED"})
    assert rejected.endswith("담당자 검토 결과 요청하신 처리는 어렵습니다.")
    # 일반 환불 예외(NEED_APPROVAL) 승인은 기존 문장 그대로
    normal = build_fixed_notice({"intent": "refund_request", "refund_decision": "NEED_APPROVAL",
                                 "refund_reason": "개봉된 상품입니다.", "approval_decision": "APPROVED"})
    assert normal.endswith("담당자 승인이 완료되어 요청이 접수되었습니다.")


def test_should_skip_supplement():
    # (추가) 없는 주문을 승인한 경우에만 보충 설명 생략
    assert should_skip_supplement({"refund_decision": "NOT_FOUND", "approval_decision": "APPROVED"}) is True
    # 없는 주문 반려: "다시 문의" 보충과 어긋나지 않으므로 보충 유지
    assert should_skip_supplement({"refund_decision": "NOT_FOUND", "approval_decision": "REJECTED"}) is False
    # 정책 예외 승인: 기존처럼 보충 유지
    assert should_skip_supplement({"refund_decision": "NEED_APPROVAL", "approval_decision": "APPROVED"}) is False
    # 승인 단계 없음(승인 대기 전·승인 불필요): 보충 유지
    assert should_skip_supplement({"refund_decision": "NOT_FOUND"}) is False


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


# ───────────── (추가) 주문번호 선택·답변 정보 조립 단위 테스트 (API 불필요) ─────────────
def test_pick_order_id():
    assert pick_order_id("ord-1003", "ord-1003 환불") == "ORD-1003"      # LLM 값이 소문자 → 대문자로 맞춤
    assert pick_order_id(" ORD-1002 ", "") == "ORD-1002"                  # 앞뒤 공백 제거
    assert pick_order_id("1003", "ORD-1003 환불 가능할까요?") == "ORD-1003"  # LLM 형식 틀림 → 원문에서 찾음
    assert pick_order_id(None, "ORD-1003환불 가능할까요?") == "ORD-1003"   # 한글이 바로 붙어 있어도 찾음
    assert pick_order_id(None, "ORD-10031 환불") is None                   # 숫자 5자리는 잘라 읽지 않음
    assert pick_order_id(None, "구매한 상품을 환불하고 싶습니다.") is None  # 주문번호 없음


def test_build_context_shows_order_for_delivery():
    # (수정) 배송 문의도 주문을 조회하므로 주문정보 줄(배송 상태)을 넣음
    state = {"intent": "delivery_inquiry", "order_id": "ORD-1007",
             "order_info": {"order_id": "ORD-1007", "status": "배송지연"}, "faq_docs": ["[FAQ-02] 배송지연 안내"]}
    context = build_context(state)
    assert "주문정보:" in context
    assert "배송지연" in context
    assert "[FAQ-02] 배송지연 안내" in context


def test_build_context_skips_order_line_without_order_id():
    # (추가) 주문번호 없는 배송 문의는 조회를 안 했으므로 주문정보 줄 없이 FAQ만
    state = {"intent": "delivery_inquiry", "order_id": None, "order_info": None, "faq_docs": ["[FAQ-01] 배송 기간"]}
    context = build_context(state)
    assert "주문정보" not in context
    assert "[FAQ-01] 배송 기간" in context


def test_build_context_skips_order_line_for_escalation():
    # (추가) 상담원 연결 문의는 주문 조회를 거치지 않으므로, 주문번호가 있어도 '조회된 주문 없음'을 넣지 않음
    state = {"intent": "human_escalation", "order_id": "ORD-1007", "order_info": None, "faq_docs": []}
    assert "주문정보" not in build_context(state)


def test_next_step_routing():
    # (추가) 문의 유형별 분기: 환불·배송 → 주문 조회, 상담원 → 승인, 계정 → FAQ
    assert next_step_after_intent("refund_request") == "lookup_order"
    assert next_step_after_intent("delivery_inquiry") == "lookup_order"
    assert next_step_after_intent("human_escalation") == "human_approval"
    assert next_step_after_intent("account_policy") == "retrieve_faq"
    # 주문 조회 후: 환불 → 환불 판정, 배송 → FAQ 검색 (승인 단계로 가지 않음)
    assert next_step_after_lookup("refund_request") == "evaluate_refund_policy"
    assert next_step_after_lookup("delivery_inquiry") == "retrieve_faq"


def test_build_fixed_notice_for_delivery():
    # (추가) 배송 문의 고정 안내: 주문번호 없음 → 주문번호 요청, 없는 주문 → 확인 요청, 주문 있음 → 없음(LLM이 배송 상태로 답함)
    assert build_fixed_notice({"intent": "delivery_inquiry", "order_id": None}) == DELIVERY_ORDER_ID_NOTICE
    assert build_fixed_notice({"intent": "delivery_inquiry", "order_id": "ORD-9999", "order_info": None}) == DELIVERY_NOT_FOUND_NOTICE
    assert build_fixed_notice({"intent": "delivery_inquiry", "order_id": "ORD-1007",
                               "order_info": {"order_id": "ORD-1007", "status": "배송지연"}}) == ""
    # 계정 문의는 주문번호가 없어도 고정 안내 없음
    assert build_fixed_notice({"intent": "account_policy", "order_id": None}) == ""


def test_build_context_shows_order_for_refund():
    # 환불 문의는 주문 조회를 거치므로 주문정보 줄을 넣음 (없는 주문이면 '조회된 주문 없음')
    state = {"intent": "refund_request", "order_id": "ORD-9999", "order_info": None,
             "refund_decision": "NOT_FOUND", "refund_reason": "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다.",
             "faq_docs": []}
    context = build_context(state)
    assert "주문정보: 조회된 주문 없음" in context
    assert "환불판정: NOT_FOUND" in context
    assert "승인결과" not in context  # 승인 단계를 거치지 않았으면 승인결과 줄 없음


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
    # (추가) 배송 문의도 주문 조회 Tool을 호출하고, 승인·환불 판정 단계는 거치지 않음
    logs = "\n".join(out["trace_logs"])
    assert "get_order(order_id=ORD-1007)" in logs
    assert "check_refund_policy" not in logs
    assert not out.get("approval_decision")


def test_delivery_without_order_id(graph):
    # (추가) 요구 사항의 배송 예시 문의(주문번호 없음): 주문번호 요청 문장으로 시작, 주문 조회·승인 없음
    _, out = start_cs_graph(graph, "주문한 상품이 아직 도착하지 않았어요.")
    assert out["intent"] == "delivery_inquiry"
    assert out["final_response"].startswith(DELIVERY_ORDER_ID_NOTICE)
    logs = "\n".join(out["trace_logs"])
    assert "get_order 호출 안 함" in logs
    assert not out.get("approval_decision")


def test_account_faq(graph):
    _, out = start_cs_graph(graph, "회원 탈퇴는 어떻게 하나요?")
    assert out["intent"] == "account_policy"
    assert out["final_response"]


def test_refund_eligible_no_interrupt(graph):
    _, out = start_cs_graph(graph, "ORD-1002 환불하고 싶어요.")
    assert out["refund_decision"] == "ELIGIBLE"
    assert "__interrupt__" not in out
    assert out["final_response"]
    # (추가) 실행 로그에 Tool 호출 결과와 분기 판단이 기록되는지 확인
    logs = out["trace_logs"]
    assert "[tool] get_order(order_id=ORD-1002) -> found=True" in logs
    assert "[tool] check_refund_policy(order_id=ORD-1002) -> ELIGIBLE" in logs
    assert "[route] needs_approval=False -> retrieve_faq" in logs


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


def test_hitl_refund_exception_approved(graph):
    # (추가) 환불 예외 승인: 확정 안내(판정 사유 + 승인 결과 문장)가 답변 맨 앞에 붙는지 확인
    tid, out = start_cs_graph(graph, "ORD-1003 환불 가능할까요?")
    assert "__interrupt__" in out
    assert "[route] needs_approval=True -> human_approval" in out["trace_logs"]  # 승인 대기 중에도 보이는 분기 로그
    done = resume_cs_graph(graph, tid, "APPROVED")
    assert done["approval_decision"] == "APPROVED"
    assert done["final_response"].startswith("수령 후 10일이 지났습니다(7일 초과).")
    assert "담당자 승인이 완료되어 요청이 접수되었습니다." in done["final_response"]


def test_refund_not_found_needs_approval(graph):
    # (추가) 목록에 없는 주문번호: NOT_FOUND 판정 후 승인 대기
    _, out = start_cs_graph(graph, "ORD-9999 환불해 주세요.")
    assert out["refund_decision"] == "NOT_FOUND"
    assert "__interrupt__" in out
    assert "[tool] get_order(order_id=ORD-9999) -> found=False" in out["trace_logs"]
    # (추가) 담당자 화면에 경우별 사유와 판정 코드가 전달됨
    payload = out["__interrupt__"][0].value
    assert payload["refund_decision"] == "NOT_FOUND"
    assert "주문 정보를 찾을 수 없어" in payload["reason"]


def test_refund_not_found_approved_without_supplement(graph):
    # (추가) 없는 주문을 승인하면 LLM 보충 없이 확정 안내 두 문장만 답변
    tid, out = start_cs_graph(graph, "ORD-9999 환불해 주세요.")
    assert "__interrupt__" in out
    done = resume_cs_graph(graph, tid, "APPROVED")
    expected = f"주문 정보를 찾을 수 없어 담당자 확인이 필요합니다. {NOT_FOUND_APPROVED_NOTICE}"
    assert done["final_response"] == expected  # 문장이 정확히 같아야 함 (보충 설명이 붙지 않음)
    assert "[generate_response] 확정 안내만 (보충 생략: 없는 주문 승인)" in done["trace_logs"]


def test_hitl_unexpected_value_rejected(graph):
    # (추가) 승인/반려가 아닌 값으로 재개하면 안전하게 반려(REJECTED) 처리
    tid, out = start_cs_graph(graph, "상담원 연결해 주세요.")
    assert "__interrupt__" in out
    assert "[route] intent=human_escalation -> human_approval" in out["trace_logs"]
    assert resume_cs_graph(graph, tid, "MAYBE")["approval_decision"] == "REJECTED"
