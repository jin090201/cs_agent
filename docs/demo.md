# cs_agent 시연 가이드

AI 고객 상담 Agent의 핵심 기능 세 가지를 5분 안에 보여 주는 순서입니다.
- 조건 분기: 문의 유형에 따라 다른 경로로 처리
- Tool 호출: 주문 조회와 환불 판정
- 사람 개입(Human-in-the-Loop): 담당자 승인·반려 후 이어서 실행

## 준비

```
cd cs_agent
venv\Scripts\activate
python -m streamlit run app.py
```
- 브라우저에서 보통 `http://localhost:8501`이 열립니다(8501을 이미 쓰고 있으면 터미널의 `Local URL` 주소를 확인). 별도 DB 서버는 필요 없습니다(SQLite 자동 생성).
- `.env`에 `OPENAI_API_KEY`가 있어야 합니다.
- 화면 구성: 왼쪽은 문의 입력·승인 버튼·답변, 오른쪽은 **실행 로그**(그래프가 지나간 노드와 Tool 호출 기록)입니다.
- 장면이 바뀔 때마다 **대화 초기화** 버튼을 누른 뒤 새 문의를 입력합니다.

## 시연 순서

### 1. 승인 없이 끝나는 환불 문의 (정상 답변)

- 입력: `ORD-1002 환불하고 싶어요.`
- 확인 포인트
  - 오른쪽 로그: `[tool] get_order(order_id=ORD-1002) -> found=True` → `[tool] check_refund_policy(order_id=ORD-1002) -> ELIGIBLE`
  - 분기 판단: `[route] needs_approval=False -> retrieve_faq`
  - 승인 단계 없이 `[retrieve_faq] ... cat=refund_request` → `[generate_response] 확정 안내 + 보충 설명`
  - 답변 첫 문장: "수령 후 7일 이내 미개봉 상품이라 환불 가능합니다." (판정 문장은 코드로 고정되어 항상 같음)
- 설명할 말: 환불 판정은 LLM이 아니라 규칙 코드가 하며, LLM은 FAQ를 근거로 보충 설명만 씁니다.

![환불 가능 답변](images/01_eligible.png)

### 2. 승인이 필요한 환불 문의 → 승인 (Human-in-the-Loop)

- 입력: `ORD-1003 환불 가능할까요?` (수령 후 10일 경과)
- 확인 포인트 (승인 대기)
  - 로그: `check_refund_policy ... -> NEED_APPROVAL` → `[route] needs_approval=True -> human_approval`
  - 화면에 "담당자 승인 대기 중"과 대기 정보(문의, 주문 정보, 판정 사유)가 나오고 그래프가 멈춥니다.

![승인 대기](images/02_approval_wait.png)

- **승인 (APPROVED)** 버튼을 누릅니다.
  - 로그: `[human_approval] 승인 대기 중 (interrupt)` → `[human_approval] decision=APPROVED` → FAQ 검색 → 답변 생성
  - 멈춘 노드의 로그는 재개한 뒤에 기록되므로, `[human_approval]` 줄은 버튼을 누른 뒤에 보입니다.
  - 답변: "수령 후 10일이 지났습니다(7일 초과). 예외 처리는 담당자 승인이 필요합니다. 담당자 승인이 완료되어 요청이 접수되었습니다. …"
- 설명할 말: `interrupt()`로 멈춘 상태를 `InMemorySaver`가 `thread_id`별로 저장하고, 버튼을 누르면 `Command(resume=...)`로 멈춘 지점부터 다시 실행합니다.

![승인 후 답변](images/03_approved.png)

### 3. 같은 문의 → 반려

- **대화 초기화** 후 `ORD-1003 환불 가능할까요?`를 다시 입력하고 **반려 (REJECTED)**를 누릅니다.
- 확인 포인트
  - 로그: `[human_approval] decision=REJECTED`
  - 답변: "… 담당자 검토 결과 요청하신 처리는 어렵습니다. …" (승인과 반려 문장도 코드로 고정)

![반려 후 답변](images/04_rejected.png)

### 4. 상담원 연결 (항상 승인 필요)

- 입력: `상담원 연결해 주세요.` → **승인 (APPROVED)**
- 확인 포인트
  - 로그: `intent=human_escalation` → 주문 조회 없이 곧바로 `[human_approval] 승인 대기 중 (interrupt)`
  - 승인 후 답변: "상담원 연결 요청이 승인되어 접수되었습니다." + 운영시간(평일 09:00~18:00, FAQ-20)

### 5. FAQ로 답하는 일반 문의 (승인 없음)

- 입력 ①: `배송은 보통 며칠 걸리나요?`
  - 로그: `[retrieve_faq] 3건 검색 (backend=memory, cat=delivery_inquiry): FAQ-01, …`
  - 답변: 결제 후 영업일 기준 1~3일 이내 출고 (FAQ-01에 있는 숫자만 사용)
- 입력 ②: `회원 탈퇴하면 적립금은 어떻게 되나요?`
  - 답변: 적립금은 즉시 소멸되며 재가입 시 복구되지 않음 (FAQ-14)
- 설명할 말: 문의 유형과 같은 분류의 FAQ 안에서만 검색해 엉뚱한 FAQ가 섞이지 않게 했습니다.

## 테스트 실행 결과

```
python -m pytest -v
```
- 측정: 2026-12-16, Windows 11, Python 3.12.10, `tests/test_cs_agent.py` 전체(단위 25 + 통합 10)
- 결과: **35 passed (33.90s)**, 벡터 저장소 backend=memory
- 통합 테스트는 실제 OpenAI를 호출하므로 실행 시간이 매번 조금씩 다릅니다.

```text
collected 35 items

tests/test_cs_agent.py::test_data_counts PASSED                          [  2%]
tests/test_cs_agent.py::test_refund_rules[ORD-1002-ELIGIBLE] PASSED      [  5%]
tests/test_cs_agent.py::test_refund_rules[ORD-1009-ELIGIBLE] PASSED      [  8%]
tests/test_cs_agent.py::test_refund_rules[ORD-1003-NEED_APPROVAL] PASSED [ 11%]
tests/test_cs_agent.py::test_refund_rules[ORD-1008-NEED_APPROVAL] PASSED [ 14%]
tests/test_cs_agent.py::test_refund_rules[ORD-1004-NEED_APPROVAL] PASSED [ 17%]
tests/test_cs_agent.py::test_refund_rules[ORD-1005-CANCEL_NOW] PASSED    [ 20%]
tests/test_cs_agent.py::test_refund_rules[ORD-1001-RETURN_AFTER_DELIVERY] PASSED [ 22%]
tests/test_cs_agent.py::test_refund_rules[ORD-1007-RETURN_AFTER_DELIVERY] PASSED [ 25%]
tests/test_cs_agent.py::test_refund_rules[ORD-1010-ALREADY_CANCELED] PASSED [ 28%]
tests/test_cs_agent.py::test_unknown_order PASSED                        [ 31%]
tests/test_cs_agent.py::test_sql_injection_is_harmless PASSED            [ 34%]
tests/test_cs_agent.py::test_clean_removes_restated_outcome PASSED       [ 37%]
tests/test_cs_agent.py::test_clean_keeps_escalation_faq_after_approval PASSED [ 40%]
tests/test_cs_agent.py::test_clean_removes_connect_promise_before_approval PASSED [ 42%]
tests/test_cs_agent.py::test_clean_keeps_faq_info_after_rejection PASSED [ 45%]
tests/test_cs_agent.py::test_clean_drops_none_marker PASSED              [ 48%]
tests/test_cs_agent.py::test_clean_removes_promise_without_notice PASSED [ 51%]
tests/test_cs_agent.py::test_validate_message PASSED                     [ 54%]
tests/test_cs_agent.py::test_describe_error_by_type PASSED               [ 57%]
tests/test_cs_agent.py::test_describe_error_hides_raw_message PASSED     [ 60%]
tests/test_cs_agent.py::test_start_rejects_empty_message PASSED          [ 62%]
tests/test_cs_agent.py::test_pick_order_id PASSED                        [ 65%]
tests/test_cs_agent.py::test_build_context_skips_order_line_without_lookup PASSED [ 68%]
tests/test_cs_agent.py::test_build_context_shows_order_for_refund PASSED [ 71%]
tests/test_cs_agent.py::test_delivery PASSED                             [ 74%]
tests/test_cs_agent.py::test_account_faq PASSED                          [ 77%]
tests/test_cs_agent.py::test_refund_eligible_no_interrupt PASSED         [ 80%]
tests/test_cs_agent.py::test_already_canceled_no_interrupt PASSED        [ 82%]
tests/test_cs_agent.py::test_refund_without_order_id PASSED              [ 85%]
tests/test_cs_agent.py::test_hitl_escalation_approved PASSED             [ 88%]
tests/test_cs_agent.py::test_hitl_refund_exception_rejected PASSED       [ 91%]
tests/test_cs_agent.py::test_hitl_refund_exception_approved PASSED       [ 94%]
tests/test_cs_agent.py::test_refund_not_found_needs_approval PASSED      [ 97%]
tests/test_cs_agent.py::test_hitl_unexpected_value_rejected PASSED       [100%]

============================= 35 passed in 33.90s =============================
```

## 시연 시 주의

- 판정 코드, 승인 여부, 확정 안내 문장은 항상 같습니다. 그 뒤의 보충 설명은 LLM 답변이라 실행할 때마다 표현이 조금씩 다를 수 있습니다.
- 승인 대기 상태는 메모리에만 저장됩니다. 대기 중에 브라우저를 새로고침하거나 서버를 다시 켜면 그 건은 이어서 처리할 수 없습니다. 이때는 문의를 새로 입력하면 됩니다.
- 실행 화면의 고객명과 주문 정보는 모두 가상 데이터입니다. 캡처할 때 브라우저 주소창, 탭, 바탕화면에 다른 개인 정보가 찍히지 않았는지 확인합니다.
- 문의는 200자까지 입력됩니다. 빈 입력이나 공백만 입력하면 경고가 나옵니다.
- 실제 결제·환불은 실행되지 않습니다. "접수되었습니다"는 승인 결과를 안내하는 문장입니다.
