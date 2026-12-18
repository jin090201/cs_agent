"""Streamlit 화면: 문의 입력 → Agent 실행 → 승인/반려 → 답변 + 실행 로그"""
import streamlit as st
from agent_core import (
    build_cs_graph, start_cs_graph, resume_cs_graph,
    MAX_MESSAGE_LENGTH, validate_message, describe_error,  # (추가) 입력 검사·오류 안내
    MissingApiKeyError,  # (추가) API 키 누락 전용 오류 (안내 문장을 그대로 보여 줘도 되는 오류)
)

st.set_page_config(page_title="cs_agent", layout="wide")

# (추가) 화면 최대 폭 제한: wide 화면에서 문장이 옆으로 너무 길게 늘어지지 않도록 본문 폭을 1200px로 제한
st.markdown(
    "<style>.block-container {max-width: 1200px; padding-top: 2rem;}</style>",
    unsafe_allow_html=True,
)

# (수정) 제목 글자 크기를 한 단계 줄임(st.title → st.header), 문구는 유지
st.header("AI 고객 상담 및 민원 처리 Agent (cs_agent)")

# (추가) 화면 표시용 한글 설명표: 내부 코드 값은 그대로 두고 옆에 한글만 덧붙여 보여 줌
INTENT_LABELS = {
    "refund_request": "환불",       # agent_core.IntentType의 코드 값과 같아야 함
    "delivery_inquiry": "배송",
    "account_policy": "계정",
    "human_escalation": "상담원 연결",
}
REFUND_DECISION_LABELS = {
    "ELIGIBLE": "환불 가능",
    "NEED_APPROVAL": "승인 필요",
    "CANCEL_NOW": "즉시 취소",
    "RETURN_AFTER_DELIVERY": "배송 후 반품",
    "ALREADY_CANCELED": "이미 취소",
    "NOT_FOUND": "주문 없음",
    "NEED_ORDER_ID": "주문번호 필요",
}


def with_label(value, labels: dict) -> str:
    """(추가) 코드 값 옆에 한글 설명을 붙임. 값이 없으면 '-', 설명표에 없으면 코드 값만 보여 줌."""
    # 값이 비어 있는 경우(예: 계정 문의라 주문·판정이 없음)
    if not value:
        return "-"
    # 설명표에 있으면 "refund (환불)" 형태로, 없으면 코드 값 그대로
    label = labels.get(value)
    return f"{value} ({label})" if label else str(value)

# 세션 상태 기본값 준비
for key, default in {
    "thread_id": None,          # 현재 상담의 대화 ID
    "interrupt_payload": None,  # 승인 대기 정보
    "state_out": None,          # 마지막 실행 결과
    "error": None,              # 화면에 보여줄 오류 메시지
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


@st.cache_resource
def load_graph():
    """그래프는 한 번만 만들어 재사용(DB·FAQ 초기화 포함)."""
    return build_cs_graph()


try:
    graph = load_graph()
except MissingApiKeyError as e:  # (수정) API 키 누락: 직접 작성한 안내 문장이라 그대로 보여 줌
    st.error(f"초기화 오류: {e}")
    st.stop()
except Exception as e:  # (수정) 그 밖의 오류(FAQ 임베딩 중 OpenAI 오류 등): 원문 대신 종류별 안내
    st.error(f"초기화 오류: {describe_error(e)}")
    st.stop()


def run_new_request(message: str) -> None:
    """새 상담 시작. 실패해도 화면이 죽지 않도록 예외를 잡습니다."""
    try:
        thread_id, out = start_cs_graph(graph, message)
        st.session_state.thread_id = thread_id
        st.session_state.state_out = out
        st.session_state.error = None
        # 승인 대기(interrupt)로 멈췄는지 확인
        if "__interrupt__" in out:
            st.session_state.interrupt_payload = out["__interrupt__"][0].value
        else:
            st.session_state.interrupt_payload = None
    except Exception as e:
        # (수정) 오류 원문 대신 종류별 한국어 안내 문장을 보여 줌
        st.session_state.error = f"상담 처리 중 오류: {describe_error(e)}"
        st.session_state.interrupt_payload = None


def resume_request(decision: str) -> None:
    """승인/반려로 재개."""
    try:
        st.session_state.state_out = resume_cs_graph(graph, st.session_state.thread_id, decision)
        st.session_state.interrupt_payload = None
        st.session_state.error = None
    except Exception as e:
        # (수정) 오류 원문 대신 종류별 안내. 승인 대기 화면은 남겨 두어 다시 누를 수 있게 함
        st.session_state.error = f"승인 처리 중 오류: {describe_error(e)}"


# (수정) 열 비율 2:1 → 3:2. 화면 폭을 제한한 만큼 로그 열을 조금 넓혀 긴 로그의 줄바꿈을 줄임
left, right = st.columns([3, 2])

with left:
    # (수정) 샘플 주문 목록 → 예시 문의 버튼. 버튼을 누르면 그 문장으로 바로 상담을 실행함
    # 문장은 docs/demo.md 시연 입력과 같게 맞춤 (문장, 버튼 아래 작은 설명)
    # (수정) 버튼 아래 설명을 "유형 · 결과" 형식으로 통일
    EXAMPLE_QUESTIONS = [
        ("ORD-1002 환불하고 싶어요.", "환불 · 승인 없이 처리"),  # (수정) "환불 · 환불 가능" 반복 표현 정리
        ("ORD-1003 환불 가능할까요?", "환불 · 승인 필요(10일 경과)"),
        ("상담원 연결해 주세요.", "상담원 연결 · 승인 필요"),
        ("배송은 보통 며칠 걸리나요?", "배송 · FAQ 안내"),
        ("회원 탈퇴하면 적립금은 어떻게 되나요?", "계정 · FAQ 안내"),
        ("ORD-1007 배송 언제 되나요?", "배송 · 주문 조회(배송지연)"),
        ("주문한 상품이 아직 도착하지 않았어요.", "배송 · 주문번호 요청"),
        ("ORD-9999 배송 언제 와요?", "배송 · 주문 없음 안내"),
        ("ORD-9999 환불해 주세요.", "환불 · 승인 필요(주문 없음)"),
    ]
    # (수정) 제목을 누르면 펼쳐지기만 한다는 점이 드러나도록 제목 문구 변경
    with st.expander("예시 문의 (펼친 뒤 버튼을 누르면 바로 실행)"):
        # (수정) 버튼 사용법 안내 문장 다듬기 (직접 입력 안내는 버튼 아래로 옮김)
        st.caption("버튼을 누르면 그 문장으로 새 상담이 바로 시작됩니다.")
        cols = st.columns(2)  # (수정) 3열 → 2열: 긴 문장이 버튼에서 잘리지 않도록
        # 예시마다 버튼 하나씩 만듦. i % 2로 왼쪽·오른쪽 열을 번갈아 고름
        for i, (question, desc) in enumerate(EXAMPLE_QUESTIONS):
            with cols[i % 2]:
                # key: 같은 화면에 버튼이 여러 개라 버튼마다 고유 이름이 필요함
                if st.button(question, key=f"example_{i}", use_container_width=True):
                    with st.spinner("답변을 만드는 중..."):
                        run_new_request(question)  # 새 상담으로 실행 (이전 대화 상태는 덮어씀)
                    st.rerun()  # 결과·승인 대기 화면을 바로 다시 그림
                st.caption(desc)
        # (수정) 버튼에 없는 샘플 주문 안내를 입력 칸 바로 위로 옮기고, 주문번호가 중간에서 끊기지 않게 주문마다 줄을 나눔
        st.caption(
            "버튼에 없는 샘플 주문은 아래 문의 입력 칸에 직접 입력해 보세요.\n"
            "- ORD-1004: 개봉, 승인 필요\n"
            "- ORD-1005: 상품준비중, 즉시 취소\n"
            "- ORD-1001: 배송중, 반품 안내\n"
            "- ORD-1010: 이미 취소"
        )
    # (수정) max_chars: MAX_MESSAGE_LENGTH(200자)까지만 입력되고 글자 수가 표시됨
    msg = st.text_area("문의 입력", height=90, max_chars=MAX_MESSAGE_LENGTH,
                       # (수정) 답변의 "(예: …)" 표기와 통일, 버튼에 없는 주문(ORD-1005)으로 직접 입력도 가능함을 보여 줌
                       placeholder="예: ORD-1005 주문 취소하고 싶어요.")

    b1, b2, _ = st.columns([1, 1, 3])
    if b1.button("상담 요청", type="primary"):
        problem = validate_message(msg)  # (수정) 빈 입력·공백·글자 수를 한 곳에서 검사
        if problem:
            st.warning(problem)
        else:
            with st.spinner("답변을 만드는 중..."):  # (수정) 안내 문구를 한국어로
                run_new_request(msg.strip())
    if b2.button("대화 초기화"):
        for k in ("thread_id", "interrupt_payload", "state_out", "error"):
            st.session_state[k] = None
        st.rerun()

    if st.session_state.error:
        st.error(st.session_state.error)

    # 승인 대기 UI
    if st.session_state.interrupt_payload:
        payload = st.session_state.interrupt_payload
        # (수정) 사유를 경고 한 줄에 바로 보여 줌 (payload가 dict가 아니면 사유 없이 표시)
        reason = payload.get("reason") if isinstance(payload, dict) else None
        # (수정) 줄표 대신 "사유:"로 구분해 문장이 끊겨 보이지 않게 함
        st.warning(f"담당자 승인 대기 중입니다. 사유: {reason}" if reason else "담당자 승인 대기 중입니다.")
        # (추가) 접기 영역과 버튼 사용법 안내
        st.caption("승인 요청 상세 정보를 펼치면 문의·주문 정보를 볼 수 있습니다. "
                   "승인 또는 반려를 누르면 멈춘 지점부터 이어서 처리됩니다.")
        # (수정) 나머지 상세 정보는 접기 영역에 넣어 화면 길이를 줄임
        with st.expander("승인 요청 상세 정보"):
            st.json(payload)
        c1, c2, _ = st.columns([1, 1, 2])
        # (수정) 버튼 이름에서 영어를 뺌. 내부로 넘기는 값(APPROVED/REJECTED)은 그대로
        if c1.button("승인", type="primary"):
            with st.spinner("승인 결과를 반영하는 중..."):
                resume_request("APPROVED")
            st.rerun()
        if c2.button("반려"):
            with st.spinner("반려 결과를 반영하는 중..."):
                resume_request("REJECTED")
            st.rerun()

    # 최종 답변
    out = st.session_state.state_out
    if out and out.get("final_response"):
        st.divider()
        st.subheader("답변")
        st.write(out["final_response"])

with right:
    st.subheader("실행 로그")
    out = st.session_state.state_out
    if out:
        # (수정) 한 줄로 길던 요약을 세 줄로 나누고, 코드 값 옆에 한글 설명을 붙임
        st.markdown(
            f"- 의도: `{with_label(out.get('intent'), INTENT_LABELS)}`\n"
            f"- 주문: `{out.get('order_id') or '-'}`\n"
            f"- 환불 판정: `{with_label(out.get('refund_decision'), REFUND_DECISION_LABELS)}`"
        )
        # (수정) 줄마다 만들던 박스를 박스 하나로 합침. 로그 내용과 순서는 그대로
        # wrap_lines=True: 긴 로그가 오른쪽에서 잘리지 않도록 줄바꿈해서 표시
        logs = out.get("trace_logs", [])
        st.code("\n".join(logs), language="text", wrap_lines=True)
    else:
        # (추가) 실행 전 빈 화면 대신 안내 문구 표시
        st.caption("상담을 요청하면 처리 과정이 여기에 표시됩니다.")
