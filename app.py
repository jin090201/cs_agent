"""Streamlit 화면: 문의 입력 → Agent 실행 → 승인/반려 → 답변 + 실행 로그"""
import streamlit as st
from agent_core import (
    build_cs_graph, start_cs_graph, resume_cs_graph,
    MAX_MESSAGE_LENGTH, validate_message, describe_error,  # (추가) 입력 검사·오류 안내
    MissingApiKeyError,  # (추가) API 키 누락 전용 오류 (안내 문장을 그대로 보여 줘도 되는 오류)
)

st.set_page_config(page_title="cs_agent", layout="wide")
st.title("AI 고객 상담 및 민원 처리 Agent (cs_agent)")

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


left, right = st.columns([2, 1])

with left:
    st.caption(
        "샘플 주문 — ORD-1002(환불 가능) / ORD-1003(10일 경과·승인 필요) / ORD-1004(개봉·승인 필요) / "
        "ORD-1005(상품준비중·즉시 취소) / ORD-1001·1007(배송중·지연·반품 안내) / ORD-1010(이미 취소)"
    )
    # (수정) max_chars: MAX_MESSAGE_LENGTH(200자)까지만 입력되고 글자 수가 표시됨
    msg = st.text_area("문의 입력", height=90, max_chars=MAX_MESSAGE_LENGTH,
                       placeholder="예) ORD-1003 환불 가능할까요?")

    b1, b2, _ = st.columns([1, 1, 3])
    if b1.button("상담 요청", type="primary"):
        problem = validate_message(msg)  # (수정) 빈 입력·공백·글자 수를 한 곳에서 검사
        if problem:
            st.warning(problem)
        else:
            with st.spinner("Agent 처리 중..."):
                run_new_request(msg.strip())
    if b2.button("대화 초기화"):
        for k in ("thread_id", "interrupt_payload", "state_out", "error"):
            st.session_state[k] = None
        st.rerun()

    if st.session_state.error:
        st.error(st.session_state.error)

    # 승인 대기 UI
    if st.session_state.interrupt_payload:
        st.warning("담당자 승인 대기 중")
        st.json(st.session_state.interrupt_payload)
        c1, c2, _ = st.columns([1, 1, 2])
        if c1.button("승인 (APPROVED)"):
            with st.spinner("재개 중..."):
                resume_request("APPROVED")
            st.rerun()
        if c2.button("반려 (REJECTED)"):
            with st.spinner("재개 중..."):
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
        st.write(f"의도: `{out.get('intent')}` | 주문: `{out.get('order_id')}` | 환불판정: `{out.get('refund_decision')}`")
        for line in out.get("trace_logs", []):
            # wrap_lines=True: 긴 로그가 오른쪽에서 잘리지 않도록 줄바꿈해서 표시
            st.code(line, language="text", wrap_lines=True)
