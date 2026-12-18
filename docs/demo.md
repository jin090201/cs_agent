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
- 화면 구성: 왼쪽은 예시 문의·문의 입력·승인 버튼·답변, 오른쪽은 **실행 로그**(그래프가 지나간 노드와 Tool 호출 기록)입니다. **예시 문의**와 **승인 요청 상세 정보**는 접혀 있으며, 제목을 누르면 펼쳐집니다.
- 장면이 바뀔 때마다 **대화 초기화** 버튼을 누른 뒤 새 문의를 입력합니다.
- 직접 입력하는 대신 **예시 문의 (펼친 뒤 버튼을 누르면 바로 실행)**를 펼쳐 아래 입력 문장과 같은 버튼을 누르면 새 상담으로 바로 실행됩니다(대화 초기화 불필요).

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
  - 화면에 "담당자 승인 대기 중입니다. 사유: 환불 정책 예외(수령 후 7일 초과 또는 개봉)라 담당자 승인이 필요합니다."가 나오고 그래프가 멈춥니다.
  - 문의·주문 정보는 **승인 요청 상세 정보**를 펼치면 보입니다.

![승인 대기](images/02_approval_wait.png)

- **승인** 버튼을 누릅니다.
  - 로그: `[human_approval] 승인 대기 중 (interrupt)` → `[human_approval] decision=APPROVED` → FAQ 검색 → 답변 생성
  - 멈춘 노드의 로그는 재개한 뒤에 기록되므로, `[human_approval]` 줄은 버튼을 누른 뒤에 보입니다.
  - 답변: "수령 후 10일이 지났습니다(7일 초과). 예외 처리는 담당자 승인이 필요합니다. 담당자 승인이 완료되어 요청이 접수되었습니다. …"
- 설명할 말: `interrupt()`로 멈춘 상태를 `InMemorySaver`가 `thread_id`별로 저장하고, 버튼을 누르면 `Command(resume=...)`로 멈춘 지점부터 다시 실행합니다.

![승인 후 답변](images/03_approved.png)

### 3. 같은 문의 → 반려

- **대화 초기화** 후 `ORD-1003 환불 가능할까요?`를 다시 입력하고 **반려**를 누릅니다.
- 확인 포인트
  - 로그: `[human_approval] decision=REJECTED`
  - 답변: "… 담당자 검토 결과 요청하신 처리는 어렵습니다. …" (승인과 반려 문장도 코드로 고정)

![반려 후 답변](images/04_rejected.png)

### 4. 상담원 연결 (항상 승인 필요)

- 입력: `상담원 연결해 주세요.` → **승인**
- 확인 포인트
  - 로그: `intent=human_escalation` → 주문 조회 없이 곧바로 `[human_approval] 승인 대기 중 (interrupt)`
  - 승인 후 답변: "상담원 연결 요청이 승인되어 접수되었습니다." + 운영시간(평일 09:00~18:00, FAQ-20)

### 5. FAQ로 답하는 일반 문의 (승인 없음)

- 입력 ①: `배송은 보통 며칠 걸리나요?`
  - 로그: `[retrieve_faq] 3건 검색 (backend=…, cat=delivery_inquiry): FAQ-01, …`
  - 답변: 주문번호 요청 문장 + 결제 후 영업일 기준 1~3일 이내 출고(FAQ-01에 있는 숫자만 사용, 2026-12-17 실행 확인)
- 입력 ②: `회원 탈퇴하면 적립금은 어떻게 되나요?`
  - 답변: 적립금은 즉시 소멸되며 재가입 시 복구되지 않음 (FAQ-14)
- 설명할 말: 문의 유형과 같은 분류의 FAQ 안에서만 검색해 엉뚱한 FAQ가 섞이지 않게 했습니다.

### 6. 주문번호가 있는 배송 문의 (주문 조회, 승인 없음)

- 입력: `ORD-1007 배송 언제 되나요?`
- 확인 포인트
  - 로그: `[route] intent=delivery_inquiry -> lookup_order` → `[tool] get_order(order_id=ORD-1007) -> found=True` → `[route] intent=delivery_inquiry -> retrieve_faq`
  - 환불 판정(`check_refund_policy`)과 승인 대기 없이 답변까지 완료
  - 답변: 조회한 주문의 배송 상태(무선 마우스, 배송지연)와 FAQ-02 배송지연 안내(2026-12-17 실행 확인)
- 설명할 말: 요구 사항의 처리 과정(배송 문의 → 주문 정보 조회 → 답변 생성)대로, 주문번호가 있으면 주문을 조회해 실제 배송 상태로 답합니다. 주문번호가 없으면 7번처럼 주문번호를 요청합니다.

### 7. 주문번호가 없는 배송 문의 (요구 사항 예시 문의)

- 입력 ①: `주문한 상품이 아직 도착하지 않았어요.`
  - 로그: `[tool] get_order 호출 안 함: 주문번호 없음` → `[generate_response] 확정 안내 + 보충 설명`
  - 답변: "배송 상태를 확인하려면 주문번호(예: ORD-1007)를 알려 주세요." + FAQ 배송 기간 안내
- 입력 ②: `ORD-9999 배송 언제 와요?`
  - 답변: "주문 정보를 찾을 수 없습니다. 주문번호를 다시 확인해 주세요." + FAQ 보충
- 설명할 말: 주문 정보를 쓸 수 없을 때 LLM이 배송 상태를 지어내지 않도록, 요청·확인 문장은 코드로 고정했습니다. 환불 문의의 주문번호 요청과 같은 방식입니다.

### 8. 없는 주문의 환불 문의 → 승인

- 입력: `ORD-9999 환불해 주세요.`
- 승인 대기 화면의 사유: "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다."
- [승인] 클릭 후 답변: "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다. 담당자 승인으로 주문 확인 요청이 접수되었습니다." (LLM 보충 설명 없음)
  - 로그: `[generate_response] 확정 안내만 (보충 생략: 없는 주문 승인)`

![없는 주문 승인](images/05_not_found_approved.png)

- 설명할 말: 승인 요청 사유는 상담원 연결 / 주문 없음 / 환불 정책 예외로 나눠 담당자에게 보여 줍니다. 없는 주문은 환불 접수가 아니라 주문 확인 요청 접수로 안내합니다.
- 설명할 말(추가): 보충 설명이 "다시 문의해 달라"고 해서 "접수되었습니다"와 어긋나는 문제가 있어, 이 경우에는 LLM을 부르지 않습니다.

## 테스트 실행 결과

```
python -m pytest -v
```
- 측정: 2026-12-17, Windows 11, Python 3.12.10, `tests/test_cs_agent.py` 전체(단위 34 + 통합 12)
- 결과: **46 passed (33.32s)**
- 최근 재확인: 2026-12-18 46 passed (31.78s)
- 이전 기록: 2026-12-17 44 passed (31.92s, 단위 33 + 통합 11)
- 이전 기록: 2026-12-17 40 passed (32.87s, 단위 29 + 통합 11)
- 이전 기록: 2026-12-16 35 passed (33.90s, 단위 25 + 통합 10)
- 통합 테스트는 실제 OpenAI를 호출하므로 실행 시간이 매번 조금씩 다릅니다.

```text
collected 46 items

tests/test_cs_agent.py::test_data_counts PASSED                          [  2%]
tests/test_cs_agent.py::test_refund_rules[ORD-1002-ELIGIBLE] PASSED      [  4%]
tests/test_cs_agent.py::test_refund_rules[ORD-1009-ELIGIBLE] PASSED      [  6%]
tests/test_cs_agent.py::test_refund_rules[ORD-1003-NEED_APPROVAL] PASSED [  8%]
tests/test_cs_agent.py::test_refund_rules[ORD-1008-NEED_APPROVAL] PASSED [ 10%]
tests/test_cs_agent.py::test_refund_rules[ORD-1004-NEED_APPROVAL] PASSED [ 13%]
tests/test_cs_agent.py::test_refund_rules[ORD-1005-CANCEL_NOW] PASSED    [ 15%]
tests/test_cs_agent.py::test_refund_rules[ORD-1001-RETURN_AFTER_DELIVERY] PASSED [ 17%]
tests/test_cs_agent.py::test_refund_rules[ORD-1007-RETURN_AFTER_DELIVERY] PASSED [ 19%]
tests/test_cs_agent.py::test_refund_rules[ORD-1010-ALREADY_CANCELED] PASSED [ 21%]
tests/test_cs_agent.py::test_unknown_order PASSED                        [ 23%]
tests/test_cs_agent.py::test_sql_injection_is_harmless PASSED            [ 26%]
tests/test_cs_agent.py::test_clean_removes_restated_outcome PASSED       [ 28%]
tests/test_cs_agent.py::test_clean_keeps_escalation_faq_after_approval PASSED [ 30%]
tests/test_cs_agent.py::test_clean_removes_connect_promise_before_approval PASSED [ 32%]
tests/test_cs_agent.py::test_clean_keeps_faq_info_after_rejection PASSED [ 34%]
tests/test_cs_agent.py::test_clean_drops_none_marker PASSED              [ 36%]
tests/test_cs_agent.py::test_clean_removes_promise_without_notice PASSED [ 39%]
tests/test_cs_agent.py::test_clean_keeps_faq_policy_sentence PASSED      [ 41%]
tests/test_cs_agent.py::test_faq_fingerprint_changes_with_text PASSED    [ 43%]
tests/test_cs_agent.py::test_build_approval_request_reasons PASSED       [ 45%]
tests/test_cs_agent.py::test_build_fixed_notice_not_found_approved PASSED [ 47%]
tests/test_cs_agent.py::test_should_skip_supplement PASSED               [ 50%]
tests/test_cs_agent.py::test_validate_message PASSED                     [ 52%]
tests/test_cs_agent.py::test_describe_error_by_type PASSED               [ 54%]
tests/test_cs_agent.py::test_describe_error_hides_raw_message PASSED     [ 56%]
tests/test_cs_agent.py::test_start_rejects_empty_message PASSED          [ 58%]
tests/test_cs_agent.py::test_pick_order_id PASSED                        [ 60%]
tests/test_cs_agent.py::test_build_context_shows_order_for_delivery PASSED [ 63%]
tests/test_cs_agent.py::test_build_context_skips_order_line_without_order_id PASSED [ 65%]
tests/test_cs_agent.py::test_build_context_skips_order_line_for_escalation PASSED [ 67%]
tests/test_cs_agent.py::test_next_step_routing PASSED                    [ 69%]
tests/test_cs_agent.py::test_build_fixed_notice_for_delivery PASSED      [ 71%]
tests/test_cs_agent.py::test_build_context_shows_order_for_refund PASSED [ 73%]
tests/test_cs_agent.py::test_delivery PASSED                             [ 76%]
tests/test_cs_agent.py::test_delivery_without_order_id PASSED            [ 78%]
tests/test_cs_agent.py::test_account_faq PASSED                          [ 80%]
tests/test_cs_agent.py::test_refund_eligible_no_interrupt PASSED         [ 82%]
tests/test_cs_agent.py::test_already_canceled_no_interrupt PASSED        [ 84%]
tests/test_cs_agent.py::test_refund_without_order_id PASSED              [ 86%]
tests/test_cs_agent.py::test_hitl_escalation_approved PASSED             [ 89%]
tests/test_cs_agent.py::test_hitl_refund_exception_rejected PASSED       [ 91%]
tests/test_cs_agent.py::test_hitl_refund_exception_approved PASSED       [ 93%]
tests/test_cs_agent.py::test_refund_not_found_needs_approval PASSED      [ 95%]
tests/test_cs_agent.py::test_refund_not_found_approved_without_supplement PASSED [ 97%]
tests/test_cs_agent.py::test_hitl_unexpected_value_rejected PASSED       [100%]

============================= 46 passed in 33.32s =============================
```

## 시연 시 주의

- 판정 코드, 승인 여부, 확정 안내 문장은 항상 같습니다. 그 뒤의 보충 설명은 LLM 답변이라 실행할 때마다 표현이 조금씩 다를 수 있습니다.
- 승인 대기 상태는 메모리에만 저장됩니다. 대기 중에 브라우저를 새로고침하거나 서버를 다시 켜면 그 건은 이어서 처리할 수 없습니다. 이때는 문의를 새로 입력하면 됩니다.
- 실행 화면의 고객명과 주문 정보는 모두 가상 데이터입니다. 캡처할 때 브라우저 주소창, 탭, 바탕화면에 다른 개인 정보가 찍히지 않았는지 확인합니다.
- 문의는 200자까지 입력됩니다. 빈 입력이나 공백만 입력하면 경고가 나옵니다.
- 실제 결제·환불은 실행되지 않습니다. "접수되었습니다"는 승인 결과를 안내하는 문장입니다.
