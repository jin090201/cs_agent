# cs_agent: AI 고객 상담 및 민원 처리 시스템

LangGraph 조건 분기, ChromaDB FAQ RAG(20개), SQLite 가상 주문(10건), `interrupt()` 사람 개입(Human-in-the-Loop)을 결합한 고객 상담 Agent입니다.

실제 결제·환불은 실행하지 않고, 안내와 판정, 승인 흐름까지만 구현했습니다.

소개 페이지: https://jin090201.github.io/cs_agent/ (앱은 로컬에서 실행합니다)

## 기술 스택

프로젝트 09(AI 고객 상담 및 민원 처리 시스템)의 추천 기술 조합인 **LangGraph + RAG + ChromaDB**를 모두 사용했습니다.

| 구분 | 사용 기술 | 역할 |
|---|---|---|
| AI Agent 프레임워크 | LangGraph 1.3.1 (`StateGraph`, `interrupt()`, `InMemorySaver`) | 조건 분기 흐름, 담당자 승인 대기·재개 |
| RAG | LangChain + OpenAI `text-embedding-3-small` | FAQ 20개 임베딩, 문의 유형별 상위 3건 검색 |
| 벡터 DB | ChromaDB (불러올 수 없으면 `InMemoryVectorStore`로 자동 전환) | FAQ 임베딩 저장·검색 |
| LLM | OpenAI `gpt-4o-mini` | 의도 분류(구조화 출력), 보충 설명 작성 |
| 관계형 DB | SQLite (`cs_orders.db`) | 가상 주문 10건 조회 |
| UI | Streamlit 1.68.0 | 예시 문의 버튼, 문의 입력, 실행 로그, 승인·반려 버튼 |
| 테스트 | pytest 9.2.0 | 단위 34건 + 통합 12건 |
| 언어 | Python 3.12.10 (3.10 이상) | |

| 핵심 학습 요소 | 구현 |
|---|---|
| 의도 분류 | `classify_intent`: LLM 구조화 출력으로 배송·환불·계정·상담원 연결 4가지 분류, 결과에 따라 다음 노드로 분기(환불·배송 → 주문 조회, 상담원 연결 → 승인 대기, 계정 → FAQ 검색) |
| 사람 개입 (Human-in-the-Loop) | `human_approval`: `interrupt()`로 그래프를 멈추고, 담당자가 화면에서 승인·반려하면 `Command(resume)`로 재개 |

## 프로젝트 요구 사항 대응

| 구분 | 요구 사항 | 구현 |
|---|---|---|
| 필수 기능 | 고객 문의 의도 분류 | `classify_intent`: LLM 구조화 출력으로 4가지 유형 분류 |
| | FAQ 기반 RAG 검색 | `retrieve_faq` + `search_faq`: 임베딩 유사도 검색, 상위 3건 |
| | 가상 주문 정보 조회 | Tool `get_order` → SQLite `cs_orders.db` |
| | 환불 정책 안내 | Tool `check_refund_policy` → 규칙 코드 `judge_refund` |
| | 담당자 승인 요청 및 처리 | `interrupt()`로 일시 정지 → 승인·반려 버튼 → `Command(resume)`로 재개. 담당자 화면에 승인 요청 사유·문의 유형·판정 코드 표시(`build_approval_request`) |
| | 상담 결과 표시 | Streamlit 답변 영역 |
| 개발 범위 | FAQ 20개 / 가상 주문 10건 / 문의 유형 4가지 | `test_data_counts`로 개수 확인 |
| | 실제 환불·결제 제외 | 안내·판정·승인까지만 구현 ([한계와 범위 밖](#한계와-범위-밖) 참고) |
| 공통 조건 | LLM API 연동 | OpenAI `gpt-4o-mini`(분류·답변), `text-embedding-3-small`(FAQ 임베딩) |
| | AI Agent 프레임워크 | LangGraph `StateGraph` |
| | Tool 1개 이상 | `@tool` 2개: `get_order`, `check_refund_policy` |
| | 입력·결과 UI | Streamlit (`app.py`) |
| | 진행 과정·도구 호출 내역 표시 | 화면의 "실행 로그" (Tool 호출 `[tool] get_order(order_id=ORD-1002) -> found=True`, 분기 판단 `[route] needs_approval=False -> retrieve_faq`, `[route] intent=delivery_inquiry -> retrieve_faq` 등) |
| | 정상·예외 테스트 5건 이상 | 46건 ([테스트](#테스트) 참고) |
| | GitHub 소스·사용 설명서 | 이 저장소와 README |
| 산출물 | 실행 프로그램 / 소스 / README / 시연 자료 | `app.py` / `agent_core.py` 등 / 이 문서 / [docs/demo.md](docs/demo.md) |
| 학습 목표 | 조건 분기 / RAG / Human-in-the-Loop | 조건 분기 3곳(문의 유형, 주문 조회 후 환불·배송, 승인 필요 여부) / FAQ 검색 / `interrupt()` 승인 |

- Tool은 LLM이 직접 고르는 방식이 아니라, 그래프의 정해진 단계(`lookup_order`, `evaluate_refund_policy`)에서 호출합니다. 환불 판정처럼 결과가 항상 같아야 하는 일을 LLM의 선택에 맡기지 않으려고 이렇게 설계했습니다. 배송 문의도 `lookup_order`에서 주문을 조회해 배송 상태를 답변에 반영합니다.
- `get_order`와 `check_refund_policy`는 각각 따로 호출해도 동작하는 Tool로 설계했습니다. 그래서 `check_refund_policy`가 주문을 DB에서 한 번 더 조회합니다(가상 주문 10건이라 비용은 작음).

## 추가 개선 사항 (필수 요구 사항 외)

1. **답변 정확도 개선**: 승인이 필요 없는 건에도 LLM이 승인을 언급하거나 처리를 약속하고, FAQ에 없는 기간을 지어내는 문제가 있었습니다. 판정·승인 결과 문장은 코드로 고정하고, LLM 보충 설명은 `clean_supplement`로 걸러 해결했습니다([답변 생성 방식](#답변-생성-방식) 참고).
2. **문의 유형별 FAQ 검색**: 문의 유형과 같은 분류의 FAQ 안에서만 검색해 다른 유형의 FAQ가 섞이지 않게 했습니다(`search_faq`, 결과가 없으면 전체 검색).
3. **주문번호 보조 추출**: LLM이 주문번호를 놓치면 정규식(`ORD-XXXX`)으로 한 번 더 찾습니다. LLM 값은 대문자로 맞춘 뒤 형식(`ORD-` + 숫자 4자리)을 검사하고, 형식이 틀리면 정규식 결과를 씁니다(`pick_order_id`).
4. **주문번호 없는 환불 문의 처리**: 요구 사항의 예시 문의 "구매한 상품을 환불하고 싶습니다."처럼 주문번호가 없으면 처음에는 '주문 없음'으로 판정되어 담당자 승인 대기로 넘어갔습니다. 판정 전 단계에서 승인 없이 주문번호를 요청하도록(`NEED_ORDER_ID`) 바꿨습니다.
5. **약속 문장 정리 확대**: 배송·계정 답변에서도 "확인해보겠습니다", "상담원에게 연결해 드리겠습니다"처럼 실제로 하지 않는 약속 문장이 나와서, 같은 정리 기능(`clean_supplement`)을 이 답변에도 적용했습니다(2026-12-16 배송 예시 문의 3회 실행에서 약속 문장 0회).
6. **입력 검사와 오류 안내**: 빈 입력을 막고 문의를 200자로 제한합니다. 예시 문의(20~30자)보다 넉넉하면서 한 번에 한 문의만 받도록 정한 값입니다. OpenAI 오류는 원문 대신 종류별 한국어 안내로 보여 줍니다([입력 검사와 오류 안내](#입력-검사와-오류-안내) 참고).
7. **안전한 기본값**: 예상 밖의 승인 값은 반려로 처리하고, SQL 인젝션 형태의 입력이 무해한지 테스트로 확인합니다.
8. **실행 환경 대응**: ChromaDB를 불러올 수 없으면 메모리 벡터 저장소로 자동 전환하고, 실행 로그에 사용 중인 저장소와 검색 분류를 표시합니다.
9. **테스트 확대**: 요구 기준(5건 이상)보다 많은 46건을 작성했습니다(단위 34 + 통합 12, 2026-12-18 재확인).
10. **문서화**: 아키텍처 다이어그램, 시연 문서, 오류 안내표, 한계, 라이선스·출처를 정리했습니다.
11. **배송 문의 주문 정보 조회**: 요구 사항 처리 과정(배송 문의 → 주문 정보 조회 → 답변 생성)에 맞춰, 주문번호가 있는 배송 문의는 주문을 조회해 배송 상태를 답변에 반영합니다. 주문번호가 없거나 없는 주문이면 주문번호 요청·확인 문장을 코드로 고정해 답변 맨 앞에 붙입니다. 환불 판정·승인 단계는 거치지 않습니다(2일차).
12. **코드 리뷰 보완**(2일차)
    - 승인 요청 사유를 상담원 연결 / 주문 없음 / 환불 정책 예외로 나눠 담당자 화면에 표시합니다(`build_approval_request`).
    - 없는 주문을 승인하면 "담당자 승인으로 주문 확인 요청이 접수되었습니다."로 안내합니다(`NOT_FOUND_APPROVED_NOTICE`). 이때는 LLM 보충 설명을 붙이지 않아, "다시 문의해 달라"처럼 앞 문장과 어긋나는 문장이 나오지 않습니다(`should_skip_supplement`).
    - ChromaDB 생성·조회에 실패해도 메모리 저장소로 자동 전환합니다(로그 `backend=memory(chroma 실패)`).
    - FAQ 내용의 해시를 저장해, FAQ 개수나 내용이 바뀌면 자동으로 재색인합니다(`faq_fingerprint`).
    - `requirements.txt`에 직접 import하는 `langchain-core`, `openai`, `pydantic`을 추가했습니다.

## 진행 현황

- 1일차(2026-12-16): 필수 기능 전체 구현, 테스트 35건 통과(단위 25 + 통합 10)
- 2일차(2026-12-17): 배송 문의 주문 정보 조회와 주문번호 요청 추가, 테스트 40건 통과(단위 29 + 통합 11)
  - 코드 리뷰 보류 항목 보완, 테스트 46건 통과(단위 34 + 통합 12, 33.32s)
- 3일차(2026-12-18): 화면 가독성 개선과 예시 문의 버튼 추가, 시연 리허설(docs/demo.md 1~8) 확인, 실행 화면 캡처 01~05 교체, 테스트 46건 통과(31.78s)
- 일차별 상세 내역, 버전별 변경 이력, 문제 해결 기록: [docs/dev-log.md](docs/dev-log.md)

## 처리 흐름

```text
classify_intent ─┬─ refund/delivery ─> lookup_order(Tool) ─┬─ refund ─> evaluate_refund_policy(Tool) ─┬─ 승인 필요 ─> human_approval ─┐
                 │                                         │                                          └─ 승인 불필요 ─────────────────┤
                 │                                         └─ delivery ───────────────────────────────────────────────────────────────┤
                 ├─ human_escalation ────────────────────────────────────────────────────────────────────> human_approval ────────────┤
                 └─ account ──────────────────────────────────────────────────────────────────────────────────────────────────────────┴─> retrieve_faq ─> generate_response
```

### 아키텍처 다이어그램

```mermaid
flowchart LR
    S([START]) --> C["classify_intent<br/>의도 분류 + 주문번호 추출"]
    C -->|refund_request / delivery_inquiry| L["lookup_order<br/>Tool: get_order"]
    C -->|human_escalation| H
    C -->|account_policy| R
    L -->|delivery_inquiry| R
    L -->|refund_request| E["evaluate_refund_policy<br/>Tool: check_refund_policy"]
    E -->|NEED_APPROVAL / NOT_FOUND| H["human_approval<br/>interrupt() 승인 대기"]
    E -->|그 외 판정| R["retrieve_faq<br/>문의 유형별 FAQ 검색"]
    H -->|"Command(resume=APPROVED / REJECTED)"| R
    R --> G["generate_response<br/>확정 안내 + LLM 보충 설명"]
    G --> F([END])
    L -.-> DB[("SQLite<br/>cs_orders.db")]
    E -.-> DB
    R -.-> V[("FAQ 벡터 저장소<br/>ChromaDB 또는 InMemory")]
```
- 상태 저장: `InMemorySaver` 체크포인터가 `thread_id`별로 그래프 상태를 저장해, `interrupt()`로 멈춘 상담을 승인·반려 버튼으로 이어서 실행합니다.
- LLM 호출은 `classify_intent`(구조화 출력)와 `generate_response` 두 곳뿐이고, 환불 판정은 LLM 없이 규칙 코드(`judge_refund`)로 정합니다.

## 문의 유형 4가지

| 유형 (intent) | 예시 문의 | 처리 경로 | 승인 | 관련 FAQ |
|---|---|---|---|---|
| `delivery_inquiry` 배송 | 주문한 상품이 아직 도착하지 않았어요. | 주문 조회 → FAQ 검색 → 답변 (주문번호 없으면 주문번호 요청) | 불필요 | 5개 (FAQ-01~05) |
| `refund_request` 환불·반품·취소 | ORD-1003 환불 가능할까요? | 주문 조회 → 환불 판정 → (필요 시 승인) → FAQ 검색 → 답변 | 판정에 따라 | 7개 (FAQ-06~12) |
| `account_policy` 계정·탈퇴·개인정보 | 회원 탈퇴는 어떻게 하나요? | FAQ 검색 → 답변 | 불필요 | 7개 (FAQ-13~19) |
| `human_escalation` 상담원 연결·민원 | 상담원과 직접 이야기하고 싶어요. | 승인 대기 → FAQ 검색 → 답변 | **항상 필요** | 1개 (FAQ-20) |

- 의도 분류는 LLM(gpt-4o-mini)이 하고, 주문번호(`ORD-XXXX`)는 LLM이 놓치거나 형식이 틀리면 정규식으로 한 번 더 찾습니다.
- 분기 판단은 실행 로그에 `[route]` 줄로 남습니다(예: `[route] intent=refund_request -> lookup_order`, 주문 조회 후 `[route] intent=delivery_inquiry -> retrieve_faq`).
- 배송 문의는 주문번호가 있으면 주문을 조회해 배송 상태(예: ORD-1007 배송지연)를 답변에 반영합니다. 주문번호가 없으면 "배송 상태를 확인하려면 주문번호(예: ORD-1007)를 알려 주세요."를, 없는 주문이면 "주문 정보를 찾을 수 없습니다. 주문번호를 다시 확인해 주세요."를 답변 맨 앞에 붙이고 FAQ 보충 설명을 덧붙입니다.
- 배송·계정·상담원 연결의 예시는 요구 사항의 예시 문의입니다. 요구 사항의 환불 예시 문의 "구매한 상품을 환불하고 싶습니다."처럼 주문번호가 없으면 주문번호를 요청합니다([환불 판정 규칙](#환불-판정-규칙)의 `NEED_ORDER_ID`).

## 환불 판정 규칙

| 주문 상태 | 판정 코드 | 안내 | 승인 |
|---|---|---|---|
| 상품준비중 | `CANCEL_NOW` | 즉시 취소·전액 환불 가능 | 불필요 |
| 배송중 / 배송지연 | `RETURN_AFTER_DELIVERY` | 수령 후 반품 안내 | 불필요 |
| 배송완료 + 7일 이내 + 미개봉 | `ELIGIBLE` | 환불 가능 | 불필요 |
| 배송완료 + 7일 초과 또는 개봉 | `NEED_APPROVAL` | 예외 처리 | **필요** |
| 취소완료 | `ALREADY_CANCELED` | 이미 취소됨 안내 | 불필요 |
| 목록에 없는 주문번호 | `NOT_FOUND` | 담당자 확인 | **필요** |
| 주문번호를 말하지 않음 | `NEED_ORDER_ID` | 주문번호 요청 (판정 전 단계) | 불필요 |

## 데이터 범위 (시연용 가상 데이터)

### 가상 주문 10건 (`cs_orders.db`, 실행 시 자동 생성)

| 주문번호 | 상품 | 금액 | 상태 | 수령 후 경과일 | 개봉 | 판정 코드 |
|---|---|---|---|---|---|---|
| ORD-1001 | 무선 헤드폰 | 189,000 | 배송중 | - | - | RETURN_AFTER_DELIVERY |
| ORD-1002 | 기계식 키보드 | 115,000 | 배송완료 | 2일 | 미개봉 | ELIGIBLE |
| ORD-1003 | 스테인리스 텀블러 | 29,000 | 배송완료 | 10일 | 미개봉 | NEED_APPROVAL |
| ORD-1004 | 영양제 60정 | 54,000 | 배송완료 | 3일 | **개봉** | NEED_APPROVAL |
| ORD-1005 | USB-C 멀티허브 | 42,000 | 상품준비중 | - | - | CANCEL_NOW |
| ORD-1006 | 울 코트 | 245,000 | 배송완료 | 5일 | 미개봉 | ELIGIBLE |
| ORD-1007 | 무선 마우스 | 78,000 | 배송지연 | - | - | RETURN_AFTER_DELIVERY |
| ORD-1008 | 카드지갑 | 63,000 | 배송완료 | 14일 | 미개봉 | NEED_APPROVAL |
| ORD-1009 | 스마트 체중계 | 49,000 | 배송완료 | 1일 | 미개봉 | ELIGIBLE |
| ORD-1010 | 디퓨저 세트 | 38,000 | 취소완료 | - | - | ALREADY_CANCELED |

- 목록에 없는 주문번호(예: ORD-9999)는 `NOT_FOUND`로 판정되어 담당자 승인 단계로 넘어갑니다.
- 고객명 등 모든 값은 실제 인물·거래와 관계없는 가상 데이터입니다.

### FAQ 20개 (`agent_core.py`의 `FAQS`)

| 분류 | 개수 | 주요 내용 |
|---|---|---|
| 배송 | 5 | 출고 기간(결제 후 1~3영업일), 배송지연, 수령지 변경, 송장 조회, 부재 시 보관 |
| 환불 | 7 | 7일 이내 미개봉 환불, 기간 경과, 개봉 상품, 반품비, 환불금 환원(2~3영업일), 즉시 취소, 부분 반품 |
| 계정 | 7 | 탈퇴 방법, 적립금·쿠폰 소멸, 재가입 제한, 거래 기록 보관, 비밀번호, 연락처 변경, 비회원 조회 |
| 상담원 | 1 | 상담원 연결 운영시간(평일 09:00~18:00)과 승인 절차 |

FAQ 문구는 시연용으로 작성한 예시이며, 실제 쇼핑몰 약관이 아닙니다.

## 답변 생성 방식

LLM에게 판정·승인 결과를 문장으로 쓰게 했더니, 승인이 필요 없는 건에 승인 이야기를 하거나 "접수하겠습니다"처럼 실제로 하지 않는 처리를 약속하고, FAQ에 없는 배송 기간("2~7일")을 지어내는 문제가 있었습니다.

프롬프트 규칙만으로는 해결되지 않아, **정확해야 하는 부분은 코드로 고정**하고 LLM은 보충 설명만 맡도록 바꿨습니다.

| 단계 | 담당 | 내용 |
|---|---|---|
| 확정 안내 | 코드 (`build_fixed_notice`) | `judge_refund`의 판정 사유 문장 + 승인·반려 결과 문장을 답변 맨 앞에 그대로 붙임. 배송 문의에서 주문번호가 없거나 없는 주문이면 주문번호 요청·확인 문장 |
| 보충 설명 | LLM (gpt-4o-mini) | 검색된 FAQ를 근거로 1~2문장 보충. 주문 정보가 있는 배송 문의와 계정 문의처럼 확정 안내가 없으면 LLM이 전체 답변 작성 |
| 보충 정리 | 코드 (`clean_supplement`) | 확정 안내와 겹치는 문장, "없음", 승인 전의 "처리하겠습니다"·"연결해 드리겠습니다"·"확인해보겠습니다"류 약속 문장, 승인·반려 후 결과를 다른 말로 되풀이하는 문장, 반복 문장 제거. 약속 문장 제거는 확정 안내가 없는 배송·계정 답변에도 적용(모든 문장이 걸러지면 원문 사용) |
| FAQ 검색 | 코드 (`search_faq`) | 문의 유형(intent)과 같은 분류의 FAQ 안에서만 상위 3건 검색, 결과가 없으면 전체 검색 |

- 프롬프트에는 값이 있는 항목만 넣습니다(예: 승인 단계를 거치지 않았으면 `승인결과` 줄 자체를 뺌).
- 실행 로그에서 확인: `[retrieve_faq] 3건 검색 (backend=chroma, cat=refund_request): ...`, `[generate_response] 확정 안내 + 보충 설명 (보충=있음)`

## 설치 및 실행 (Python 3.10 이상)

```bash
python -m venv venv
venv\Scripts\activate           # Windows
pip install -r requirements.txt
```
프로젝트 폴더에 `.env` 파일을 만들고 키를 입력합니다(Git에 올리지 않음). `.env.example`을 참고하세요.
```env
OPENAI_API_KEY=sk-본인-키-입력
```
```bash
python -m pytest -v
python -m streamlit run app.py
```
- 브라우저에서 보통 `http://localhost:8501`이 열립니다. 8501 포트를 이미 쓰고 있으면 `8502`처럼 다른 번호로 열리므로, 터미널에 나온 `Local URL` 주소를 확인하세요. 처음 실행할 때 나오는 `Email:` 입력은 엔터로 넘어가면 됩니다.
- 별도 DB 서버는 필요 없습니다. `cs_orders.db`(SQLite)는 첫 실행 때 자동으로 생성됩니다.
- FAQ 내용을 수정했다면 `chroma_cs_faq/` 폴더를 삭제한 뒤 다시 실행하세요.
- 실행 중인 화면은 그래프를 한 번만 만들어 재사용하므로, 코드를 고친 뒤에는 `Ctrl + C`로 끄고 다시 실행해야 반영됩니다.

### 실행 파일(.exe)이 차단되는 경우

보안 설정에 따라 가상환경의 `streamlit.exe`, `pytest.exe` 같은 실행 파일이 차단될 수 있습니다.

이 문서의 실행 명령은 python으로 모듈을 실행하는 표준 방식이라 이때도 그대로 쓸 수 있습니다(보안 설정은 우회하지 않습니다).
```bash
python -m pytest -v
python -m streamlit run app.py
```

### ChromaDB를 불러올 수 없는 경우

실행 환경에 따라 chromadb가 사용하는 확장 모듈(DLL)을 불러오지 못해 import가 실패할 수 있습니다. 저장소 생성·조회 중 오류가 나는 경우도 같습니다.

이때는 LangChain `InMemoryVectorStore`로 **자동 전환**되며, 검색 방식(OpenAI 임베딩 + 코사인 유사도, 상위 3건)은 같습니다.
- 사용 중인 저장소는 실행 로그의 `[retrieve_faq] ... (backend=chroma 또는 memory)`에서 확인할 수 있습니다. 생성·조회 실패로 전환된 경우에는 `memory(chroma 실패)`로 표시됩니다.
- OpenAI 오류(키·사용 한도)는 저장소를 바꿔도 같은 오류가 나므로 전환하지 않고 화면의 오류 안내로 보여 줍니다.
- 메모리 저장소는 디스크에 저장하지 않으므로, 실행할 때마다 FAQ 20개를 다시 임베딩해 소액 비용이 발생합니다.

### LangGraph 버전 고정 이유

`langgraph-sdk` 0.4.16부터 새로 쓰는 JSON 확장 모듈을 일부 Windows 환경에서 불러오지 못해, 기존 JSON 모듈을 쓰는 `langgraph==1.3.1`, `langgraph-sdk==0.4.15`로 고정했습니다(langgraph 1.3.2부터는 sdk 0.4.16 이상을 요구함).
- 확인 환경(2026-12-18): Windows 11, Python 3.12.10, langgraph 1.3.1, langgraph-sdk 0.4.15, langchain 1.5.3, langchain-openai 1.8.10, streamlit 1.68.0, pytest 9.2.0 → `python -m pytest -v` 46건 통과(통합 12건 포함)

## 샘플 문의 (시연 순서)

| 문의 | 판정 코드 | 승인 | 기대 결과 |
|---|---|---|---|
| `ORD-1002 환불하고 싶어요.` | ELIGIBLE | 불필요 | 7일 이내 미개봉이라 환불 가능 안내 |
| `ORD-1003 환불 가능할까요?` | NEED_APPROVAL | **필요** | 10일 경과 → 승인 대기 → 승인 시 "접수", 반려 시 "처리 어려움" |
| `ORD-1004 환불해 주세요.` | NEED_APPROVAL | **필요** | 개봉 상품 → 승인 대기 |
| `ORD-1005 취소하고 싶어요.` | CANCEL_NOW | 불필요 | 상품준비중이라 즉시 취소·전액 환불 가능 안내 |
| `ORD-1001 반품하고 싶어요.` | RETURN_AFTER_DELIVERY | 불필요 | 배송중 → 수령 후 7일 이내 미개봉이면 반품 가능 안내 |
| `ORD-1007 환불 가능한가요?` | RETURN_AFTER_DELIVERY | 불필요 | 배송지연 → 수령 후 반품 안내 |
| `ORD-1010 환불해 주세요.` | ALREADY_CANCELED | 불필요 | 이미 취소된 주문 안내 |
| `ORD-9999 환불해 주세요.` | NOT_FOUND | **필요** | 없는 주문 → 승인 대기 |
| `구매한 상품을 환불하고 싶습니다.` | NEED_ORDER_ID | 불필요 | 주문번호가 없어 주문번호(예: ORD-1002)를 요청 |
| `상담원 연결해 주세요.` | (human_escalation) | **필요** | 승인 시 상담원 연결 접수 + 운영시간(FAQ-20) 안내 |
| `ORD-1007 배송 언제 되나요?` | (delivery_inquiry) | 불필요 | 주문 조회 → 배송지연 상태와 FAQ 근거 안내 |
| `주문한 상품이 아직 도착하지 않았어요.` | (delivery_inquiry) | 불필요 | 주문번호 요청 + FAQ 근거 배송 기간 안내 |
| `배송은 보통 며칠 걸리나요?` | (delivery_inquiry) | 불필요 | 주문번호 요청 + FAQ-01 근거로 출고 1~3영업일 안내 |
| `회원 탈퇴하면 적립금은 어떻게 되나요?` | (account_policy) | 불필요 | FAQ-14 근거로 적립금 소멸 안내 |

판정 코드와 승인 여부는 코드로 정해지므로 항상 같고, 보충 설명 문장은 LLM 답변이라 실행할 때마다 조금씩 달라질 수 있습니다.

## 테스트

`tests/test_cs_agent.py` 총 46건(2026-12-18 Windows 11 PC에서 46건 통과, 31.78s)

| 구분 | 건수 | 내용 | API 키 |
|---|---|---|---|
| 단위 | 34 | 데이터 개수(주문 10·FAQ 20), 환불 판정 규칙 9건(판정 코드 5종: ELIGIBLE·NEED_APPROVAL·CANCEL_NOW·RETURN_AFTER_DELIVERY·ALREADY_CANCELED), 없는 주문(NOT_FOUND), SQL 인젝션 입력 방어, 보충 설명 정리 6건(결과 되풀이·연결 약속 제거, 반려·상담원 연결 후 FAQ 문장 유지, "없음" 제거, 확정 안내 없는 답변의 약속 문장 제거), 입력 검사·오류 안내 4건(빈 입력·200자 제한, 오류 종류별 안내, 오류 원문 숨김, 빈 입력 시 그래프 실행 전 차단), 주문번호 선택 1건(대문자 변환·형식 검사·숫자 5자리 거부), 답변 정보 조립 4건(배송 문의의 주문정보 표시, 주문번호 없는 배송 문의와 상담원 연결 문의의 주문정보 줄 제외, 환불 문의의 주문정보·판정 표시), 분기 판단 1건(문의 유형별·주문 조회 후 다음 단계), 배송 문의 확정 안내 1건(주문번호 없음·없는 주문·주문 있음·계정 문의), 리뷰 보완 5건(FAQ 정책 문장 유지, FAQ 내용 해시, 승인 요청 사유, 없는 주문 승인·반려 문장, 없는 주문 승인 시 보충 생략 판단) | 불필요 |
| 통합 | 12 | 배송 문의(주문 조회, 승인 없음), 주문번호 없는 배송 문의(주문번호 요청), 계정 문의, 환불 가능(승인 없이 완료, Tool·분기 로그 기록), 이미 취소(승인 없음), 주문번호 없는 환불(주문번호 요청), 상담원 연결 승인(APPROVED), 환불 예외 반려(REJECTED), 환불 예외 승인(APPROVED), 없는 주문(NOT_FOUND 승인 대기), 없는 주문 승인(보충 설명 없이 확정 안내만), 예상 밖 재개 값(반려 처리) | 필요 |

### 통합 테스트 시나리오 12건

| 테스트 | 입력 | 확인하는 것 |
|---|---|---|
| `test_delivery` | `ORD-1007 배송 언제 되나요?` | 배송 문의(`delivery_inquiry`)로 분류, `get_order` 주문 조회, 환불 판정·승인 단계 없이 답변 생성 |
| `test_delivery_without_order_id` | `주문한 상품이 아직 도착하지 않았어요.` | 답변이 주문번호 요청 문장으로 시작, 주문 조회·승인 단계 없음 |
| `test_account_faq` | `회원 탈퇴는 어떻게 하나요?` | 계정 문의(`account_policy`)로 분류, 답변 생성 |
| `test_refund_eligible_no_interrupt` | `ORD-1002 환불하고 싶어요.` | 판정 `ELIGIBLE`, 승인 대기 없이 답변까지 완료, 실행 로그에 Tool 호출 결과와 분기 판단 기록 |
| `test_already_canceled_no_interrupt` | `ORD-1010 환불해 주세요.` | 판정 `ALREADY_CANCELED`, 승인 대기 없음 |
| `test_refund_without_order_id` | `구매한 상품을 환불하고 싶습니다.` | 판정 `NEED_ORDER_ID`, 승인 대기 없음, 답변에 주문번호 요청 포함 |
| `test_hitl_escalation_approved` | `상담원 연결해 주세요.` | `interrupt()`로 멈춤 → `APPROVED`로 재개 → 승인 결과 저장 |
| `test_hitl_refund_exception_rejected` | `ORD-1003 환불 가능할까요?` | `interrupt()`로 멈춤 → `REJECTED`로 재개 → 반려 결과 저장 |
| `test_hitl_refund_exception_approved` | `ORD-1003 환불 가능할까요?` | 승인 대기 중 로그에 `[route] needs_approval=True -> human_approval` → `APPROVED`로 재개 → 답변 맨 앞에 판정 사유와 승인 결과 문장 |
| `test_refund_not_found_needs_approval` | `ORD-9999 환불해 주세요.` | 판정 `NOT_FOUND`, `get_order` 결과 `found=False`, 승인 대기, 승인 요청 사유 "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다." |
| `test_refund_not_found_approved_without_supplement` | `ORD-9999 환불해 주세요.` → 승인 | 최종 답변이 "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다. 담당자 승인으로 주문 확인 요청이 접수되었습니다."와 정확히 같음, 로그 `보충 생략` |
| `test_hitl_unexpected_value_rejected` | `상담원 연결해 주세요.` | 승인·반려가 아닌 값(`MAYBE`)으로 재개하면 반려(`REJECTED`)로 처리 |

답변 문장은 LLM이 생성해 매번 달라질 수 있으므로, 테스트는 답변 내용 대신 분류·판정·승인 결과와 답변이 비어 있지 않은지를 확인합니다.

- 통합 테스트는 `.env`에 `OPENAI_API_KEY`가 있을 때만 실행되고, 없으면 skipped 처리됩니다.
- 통합 테스트는 실제 OpenAI를 호출하므로 소액 비용이 발생합니다.
- 의도 분류는 LLM이 하므로 통합 테스트 결과가 가끔 흔들릴 수 있습니다.

## 실행 화면

시연 순서와 화면별 확인 포인트는 [docs/demo.md](docs/demo.md)에 정리했습니다.
진행 현황, 버전별 변경 이력, 문제 해결 기록은 [docs/dev-log.md](docs/dev-log.md)에 있습니다.

**환불 가능(ORD-1002)**: 답변과 실행 로그(Tool 호출 내역)

![환불 가능 답변](docs/images/01_eligible.png)

**승인 대기(ORD-1003)**: 승인 요청 사유, 접힌 상세 정보, 승인·반려 버튼

![승인 대기](docs/images/02_approval_wait.png)

**승인 후 답변**: 확정 안내(보충 설명은 실행마다 붙거나 생략될 수 있음), `[human_approval] decision=APPROVED` 로그

![승인 후 답변](docs/images/03_approved.png)

**반려 후 답변**: 같은 문의를 반려한 결과, 반려 확정 안내와 `[human_approval] decision=REJECTED` 로그

![반려 후 답변](docs/images/04_rejected.png)

**없는 주문 승인(ORD-9999)**: 확정 안내 두 문장만 답변하고 LLM 보충 설명은 생략, `[generate_response] 확정 안내만 (보충 생략: 없는 주문 승인)` 로그

![없는 주문 승인](docs/images/05_not_found_approved.png)

## 입력 검사와 오류 안내

- **입력 검사** (`validate_message`): 빈 입력·공백만 있는 입력은 막고, 문의는 **200자 이내**로 제한합니다(`MAX_MESSAGE_LENGTH`). 화면 입력창도 200자까지만 입력됩니다. `start_cs_graph`를 직접 호출해도 그래프 실행 전에 같은 검사를 합니다.
- **오류 안내** (`describe_error`): 오류 원문(영어 메시지, 키 일부 등) 대신 종류별 한국어 안내를 보여 줍니다. 화면을 처음 띄울 때 나는 초기화 오류도 같은 방식으로 안내하고, API 키 누락(`MissingApiKeyError`)만 직접 작성한 안내 문장을 그대로 보여 줍니다.

| 오류 종류 | 화면 안내 |
|---|---|
| 인증 실패·권한 없음 | API 키가 올바르지 않거나 권한이 없습니다. .env의 OPENAI_API_KEY를 확인하세요. |
| 크레딧 부족 | OpenAI 사용 한도(크레딧)가 부족합니다. 결제 설정을 확인하세요. |
| 요청 한도 초과 | 요청이 많아 잠시 처리할 수 없습니다. 잠시 후 다시 시도하세요. |
| 시간 초과 | 응답 시간이 초과되었습니다. 잠시 후 다시 시도하세요. |
| 연결 실패 | OpenAI 서버에 연결할 수 없습니다. 네트워크(프록시·방화벽)를 확인하세요. |
| OpenAI 서버 오류 | OpenAI 서버에 일시적인 문제가 있습니다. 잠시 후 다시 시도하세요. |
| 그 밖의 오류 | 처리 중 예상하지 못한 오류가 발생했습니다. (오류 종류 이름만 표시) |

- 승인 처리 중 오류가 나면 승인 대기 화면이 그대로 남아 버튼을 다시 누를 수 있습니다.

## 한계와 범위 밖

- **범위 밖**: 실제 결제·환불 실행, 로그인·회원가입, 앱 클라우드 배포 (소개 페이지만 GitHub Pages로 공개)
- **결제·환불 미연동**: "접수되었습니다"는 승인 결과를 안내하는 문장일 뿐이며, 결제 시스템이나 주문 상태를 실제로 바꾸지 않습니다.
- **승인 대기 상태 휘발성 (`InMemorySaver`)**: 그래프 상태(체크포인트)를 프로그램 메모리에만 저장합니다.
  - Streamlit 서버를 끄거나 다시 실행하면 승인 대기 중이던 상담은 이어서 처리할 수 없습니다.
  - 브라우저를 새로고침하면 화면이 기억하던 `thread_id`가 사라져 대기 중인 건을 다시 불러올 수 없습니다.
  - 여러 서버나 여러 담당자가 같은 승인 대기 목록을 공유할 수 없습니다.
  - 실서비스라면 SQLite·Postgres 같은 영구 저장 체크포인터와 승인 대기 목록 화면이 필요합니다.
- **비용**: 요청마다 OpenAI를 호출하므로 비용이 발생합니다. 문의 길이는 200자로 제한하지만, 일일 호출 횟수 제한은 없습니다.
- **FAQ 검색 한계**: 임베딩 유사도 검색이라 표현이 많이 다르면 관련 FAQ를 놓칠 수 있습니다. 예: "포장을 뜯었는데 환불되나요?"에서 FAQ-08(개봉 상품)이 상위 3건에 들지 않음. 주문번호가 있는 환불 문의는 판정 문장이 코드로 고정되어 있어 영향이 작습니다.
- **데이터**: 주문 10건과 고객명은 시연용 가상 데이터입니다.

## 폴더 구조

`agent_core.py`(그래프·DB·Tool·답변 생성), `app.py`(Streamlit UI), `tests/test_cs_agent.py`(테스트), `pytest.ini`, `requirements.txt`, `.env.example`(환경 변수 예시), `docs/index.md`(GitHub Pages 소개 페이지), `docs/demo.md`(시연 순서), `docs/dev-log.md`(진행 현황·문제 해결 기록), `docs/images/`(캡처 이미지), `LICENSE`(MIT 라이선스)

## 라이선스

이 프로젝트는 MIT 라이선스를 따릅니다. 자세한 내용은 [LICENSE](LICENSE) 파일을 참고하시기 바랍니다. (개발자: Jin)

### 사용한 오픈소스 (2026-12-16 설치 버전 기준)

| 패키지 | 버전 | 라이선스 |
|---|---|---|
| langgraph / langgraph-sdk | 1.3.1 / 0.4.15 | MIT |
| langchain / langchain-core / langchain-openai / langchain-chroma | 1.5.3 / 1.9.5 / 1.8.10 / 1.2.0 | MIT |
| pydantic / pytest | 2.14.4 / 9.2.0 | MIT |
| openai / streamlit / chromadb | 3.70.0 / 1.68.0 / 1.5.9 | Apache-2.0 |
| python-dotenv | 1.2.4 | BSD-3-Clause |

- 이 저장소에는 위 패키지의 소스를 포함하지 않으며, `requirements.txt`로 설치해 사용합니다. 각 패키지의 라이선스는 해당 프로젝트를 따릅니다.

### 데이터와 자료 출처

- 가상 주문 10건과 FAQ 20개는 시연을 위해 직접 작성한 데이터이며, 실제 쇼핑몰 약관이나 실제 인물·거래와 관계없습니다.
- `docs/images/`의 실행 화면은 직접 캡처한 이미지입니다.
- OpenAI API를 사용하므로 실행하려면 본인의 API 키가 필요하며, API 이용은 OpenAI 이용 약관을 따릅니다.
- 이 프로젝트는 OpenAI, LangChain 등 사용한 서비스·라이브러리 제공사와 관계없는 개인 프로젝트입니다.
