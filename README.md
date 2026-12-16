# cs_agent: AI 고객 상담 및 민원 처리 시스템

LangGraph 조건 분기, ChromaDB FAQ RAG(20개), SQLite 가상 주문(10건), `interrupt()` Human-in-the-Loop를 결합한 고객 상담 Agent입니다.
실제 결제·환불은 실행하지 않고, 안내와 판정, 승인 흐름까지만 구현했습니다.

## 처리 흐름
```text
classify_intent ─┬─ refund_request ─> lookup_order(Tool) ─> evaluate_refund_policy(Tool) ─┬─ 승인 필요 ─> human_approval ─┐
                 ├─ human_escalation ────────────────────────────────────────────────────> human_approval ──────────────┤
                 └─ delivery/account ─────────────────────────────────────────────────────┴─ 승인 불필요 ──────────────┴─> retrieve_faq ─> generate_response
```

### 아키텍처 다이어그램
```mermaid
flowchart LR
    S([START]) --> C["classify_intent<br/>의도 분류 + 주문번호 추출"]
    C -->|refund_request| L["lookup_order<br/>Tool: get_order"]
    C -->|human_escalation| H
    C -->|delivery_inquiry / account_policy| R
    L --> E["evaluate_refund_policy<br/>Tool: check_refund_policy"]
    E -->|NEED_APPROVAL / NOT_FOUND| H["human_approval<br/>interrupt() 승인 대기"]
    E -->|그 외 판정| R["retrieve_faq<br/>문의 유형별 FAQ 검색"]
    H -->|"Command(resume=APPROVED / REJECTED)"| R
    R --> G["generate_response<br/>확정 안내 + LLM 보충 설명"]
    G --> F([END])
    L -.-> DB[("SQLite<br/>cs_orders.db")]
    E -.-> DB
    R -.-> V[("FAQ 벡터 저장소<br/>ChromaDB 또는 InMemory")]
```
- 상태 저장: `InMemorySaver` 체크포인터가 `thread_id`별로 그래프 상태를 저장해, `interrupt()`로 멈춘 상담을 승인/반려 버튼으로 이어서 실행합니다.
- LLM 호출은 `classify_intent`(구조화 출력)와 `generate_response` 두 곳뿐이고, 환불 판정은 LLM 없이 규칙 코드(`judge_refund`)로 정합니다.

## 문의 유형 4가지
| 유형 (intent) | 예시 문의 | 처리 경로 | 승인 | 관련 FAQ |
|---|---|---|---|---|
| `delivery_inquiry` 배송 | 배송은 보통 며칠 걸리나요? | FAQ 검색 → 답변 | 불필요 | 5개 (FAQ-01~05) |
| `refund_request` 환불·반품·취소 | ORD-1003 환불 가능할까요? | 주문 조회 → 환불 판정 → (필요 시 승인) → FAQ 검색 → 답변 | 판정에 따라 | 7개 (FAQ-06~12) |
| `account_policy` 계정·탈퇴·개인정보 | 회원 탈퇴하면 적립금은 어떻게 되나요? | FAQ 검색 → 답변 | 불필요 | 7개 (FAQ-13~19) |
| `human_escalation` 상담원 연결·민원 | 상담원 연결해 주세요. | 승인 대기 → FAQ 검색 → 답변 | **항상 필요** | 1개 (FAQ-20) |

- 의도 분류는 LLM(gpt-4o-mini)이 하고, 주문번호(`ORD-XXXX`)는 LLM이 놓치면 정규식으로 한 번 더 찾습니다.

## 환불 판정 규칙
| 주문 상태 | 판정 | 승인 |
|---|---|---|
| 상품준비중 | 즉시 취소 가능 | 불필요 |
| 배송중 / 배송지연 | 수령 후 반품 안내 | 불필요 |
| 배송완료 + 7일 이내 + 미개봉 | 환불 가능 | 불필요 |
| 배송완료 + 7일 초과 또는 개봉 | 예외 처리 | **필요** |
| 취소완료 | 이미 취소됨 안내 | 불필요 |
| 주문 없음 | 담당자 확인 | **필요** |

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
| 확정 안내 | 코드 (`build_fixed_notice`) | `judge_refund`의 판정 사유 문장 + 승인/반려 결과 문장을 답변 맨 앞에 그대로 붙임 |
| 보충 설명 | LLM (gpt-4o-mini) | 검색된 FAQ를 근거로 1~2문장 보충. 배송·계정 문의처럼 판정이 없으면 LLM이 전체 답변 작성 |
| 보충 정리 | 코드 (`clean_supplement`) | 확정 안내와 겹치는 문장, "없음", 승인 전의 "처리하겠습니다"·"연결해 드리겠습니다"류 약속 문장, 승인·반려 후 결과를 다른 말로 되풀이하는 문장, 반복 문장 제거 |
| FAQ 검색 | 코드 (`search_faq`) | 문의 유형(intent)과 같은 분류의 FAQ 안에서만 상위 3건 검색, 결과가 없으면 전체 검색 |

- 프롬프트에는 값이 있는 항목만 넣습니다(예: 승인 단계를 거치지 않았으면 `승인결과` 줄 자체를 뺌).
- 실행 로그에서 확인: `[retrieve_faq] 3건 검색 (backend=memory, cat=refund_request): ...`, `[generate_response] 확정 안내 + 보충 설명 (보충=있음)`

## 설치 및 실행 (Python 3.10 이상)
```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
```
프로젝트 폴더에 `.env` 파일을 만들고 키를 입력합니다(Git에 올리지 않음). `.env.example`을 참고하세요.
```env
OPENAI_API_KEY=sk-본인-키-입력
```
```bash
pytest -v
streamlit run app.py
```
- 브라우저에서 `http://localhost:8501`이 열립니다. 처음 실행할 때 나오는 `Email:` 입력은 엔터로 넘어가면 됩니다.
- 별도 DB 서버는 필요 없습니다. `cs_orders.db`(SQLite)는 첫 실행 때 자동으로 생성됩니다.
- FAQ 내용을 수정했다면 `chroma_cs_faq/` 폴더를 삭제한 뒤 다시 실행하세요.
- 실행 중인 화면은 그래프를 한 번만 만들어 재사용하므로, 코드를 고친 뒤에는 `Ctrl + C`로 끄고 다시 실행해야 반영됩니다.

### 실행 파일(.exe)이 차단되는 PC
Device Guard 같은 애플리케이션 제어 정책이 가상환경의 `streamlit.exe`, `pytest.exe`를 막으면 `조직의 Device Guard 정책에 의해 차단되었습니다` 오류가 납니다.
이때는 python으로 모듈을 실행하는 표준 방식을 쓰세요(보안 정책은 우회하지 않습니다).
```bash
python -m pytest -v
python -m streamlit run app.py
```

### 보안 정책으로 ChromaDB가 막힌 PC
chromadb는 import될 때 grpc를 함께 불러옵니다. 회사 PC처럼 애플리케이션 제어 정책이 grpc DLL을 차단하면 ChromaDB를 쓸 수 없습니다.
이때는 LangChain `InMemoryVectorStore`로 **자동 전환**되며, 검색 방식(OpenAI 임베딩 + 코사인 유사도, 상위 3건)은 같습니다.
- 사용 중인 저장소는 실행 로그의 `[retrieve_faq] ... (backend=chroma 또는 memory)`에서 확인할 수 있습니다.
- 메모리 저장소는 디스크에 저장하지 않으므로 실행할 때마다 FAQ 20개를 다시 임베딩합니다(소액 비용).

### LangGraph 버전 고정 이유
`langgraph-sdk` 0.4.16부터 쓰는 `meteorjson` DLL도 같은 정책으로 차단되어, `orjson`을 쓰는 `langgraph==1.3.1`, `langgraph-sdk==0.4.15`로 고정했습니다(langgraph 1.3.2부터는 sdk 0.4.16 이상을 요구함).
- 확인 환경(2026-12-16): Windows 11, Python 3.12.10, langgraph 1.3.1, langgraph-sdk 0.4.15, langchain 1.7.0, langchain-openai 1.8.10, streamlit 1.68.0, pytest 9.2.0 → `pytest -v` 23건 통과(통합 6건 포함, backend=memory)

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
| `상담원 연결해 주세요.` | (human_escalation) | **필요** | 승인 시 상담원 연결 접수 + 운영시간(FAQ-20) 안내 |
| `배송은 보통 며칠 걸리나요?` | (delivery_inquiry) | 불필요 | FAQ-01 근거로 출고 1~3영업일 안내 |
| `회원 탈퇴하면 적립금은 어떻게 되나요?` | (account_policy) | 불필요 | FAQ-14 근거로 적립금 소멸 안내 |

판정 코드와 승인 여부는 코드로 정해지므로 항상 같고, 보충 설명 문장은 LLM 답변이라 실행할 때마다 조금씩 달라질 수 있습니다.

## 테스트
`tests/test_cs_agent.py` 총 23건 (2026-12-16 Windows 11 PC에서 23건 통과, 20.02s)

| 구분 | 건수 | 내용 | API 키 |
|---|---|---|---|
| 단위 | 17 | 데이터 개수(주문 10·FAQ 20), 환불 판정 규칙 9종(ELIGIBLE·NEED_APPROVAL·CANCEL_NOW·RETURN_AFTER_DELIVERY·ALREADY_CANCELED), 없는 주문(NOT_FOUND), SQL 인젝션 입력 방어, 보충 설명 정리 5종(결과 되풀이·연결 약속 제거, 반려·상담원 연결 후 FAQ 문장 유지, "없음" 제거) | 불필요 |
| 통합 | 6 | 배송 문의, 계정 FAQ, 환불 가능(승인 없이 완료), 이미 취소(승인 없음), 상담원 연결 승인(APPROVED), 환불 예외 반려(REJECTED) | 필요 |

### 통합 테스트 시나리오 6건
| 테스트 | 입력 | 확인하는 것 |
|---|---|---|
| `test_delivery` | `ORD-1007 배송 언제 되나요?` | 주문번호가 있어도 배송 문의(`delivery_inquiry`)로 분류, 답변 생성 |
| `test_account_faq` | `회원 탈퇴는 어떻게 하나요?` | 계정 문의(`account_policy`)로 분류, 답변 생성 |
| `test_refund_eligible_no_interrupt` | `ORD-1002 환불하고 싶어요.` | 판정 `ELIGIBLE`, 승인 대기 없이 답변까지 완료 |
| `test_already_canceled_no_interrupt` | `ORD-1010 환불해 주세요.` | 판정 `ALREADY_CANCELED`, 승인 대기 없음 |
| `test_hitl_escalation_approved` | `상담원 연결해 주세요.` | `interrupt()`로 멈춤 → `APPROVED`로 재개 → 승인 결과 저장 |
| `test_hitl_refund_exception_rejected` | `ORD-1003 환불 가능할까요?` | `interrupt()`로 멈춤 → `REJECTED`로 재개 → 반려 결과 저장 |

답변 문장은 LLM이 생성해 매번 달라질 수 있으므로, 테스트는 답변 내용 대신 분류·판정·승인 결과와 답변이 비어 있지 않은지를 확인합니다.

- 통합 테스트는 `.env`에 `OPENAI_API_KEY`가 있을 때만 실행되고, 없으면 skipped 처리됩니다.
- 통합 테스트는 실제 OpenAI를 호출하므로 소액 비용이 발생합니다.
- 의도 분류는 LLM이 하므로 통합 테스트 결과가 가끔 흔들릴 수 있습니다.

## 실행 화면
시연 순서와 화면별 확인 포인트는 [docs/demo.md](docs/demo.md)에 정리했습니다.

**환불 가능(ORD-1002)**: 답변과 실행 로그(Tool 호출 내역)

![환불 가능 답변](docs/images/01_eligible.png)

**승인 대기(ORD-1003)**: 담당자 승인 대기 정보와 승인/반려 버튼

![승인 대기](docs/images/02_approval_wait.png)

**승인 후 답변**: 확정 안내 + 보충 설명, `[human_approval] decision=APPROVED` 로그

![승인 후 답변](docs/images/03_approved.png)

## 한계와 범위 밖
- **범위 밖**: 실제 결제·환불 실행, 로그인·회원가입, 클라우드 배포
- **결제·환불 미연동**: "접수되었습니다"는 승인 결과를 안내하는 문장일 뿐이며, 결제 시스템이나 주문 상태를 실제로 바꾸지 않습니다.
- **승인 대기 상태 휘발성 (`InMemorySaver`)**: 그래프 상태(체크포인트)를 프로그램 메모리에만 저장합니다.
  - Streamlit 서버를 끄거나 다시 실행하면 승인 대기 중이던 상담은 이어서 처리할 수 없습니다.
  - 브라우저를 새로고침하면 화면이 기억하던 `thread_id`가 사라져 대기 중인 건을 다시 불러올 수 없습니다.
  - 여러 서버나 여러 담당자가 같은 승인 대기 목록을 공유할 수 없습니다.
  - 실서비스라면 SQLite·Postgres 같은 영구 저장 체크포인터와 승인 대기 목록 화면이 필요합니다.
- **비용**: 요청마다 OpenAI를 호출합니다. 일일 호출 제한은 없습니다.
- **FAQ 검색 한계**: 임베딩 유사도 검색이라 표현이 많이 다르면 관련 FAQ를 놓칠 수 있습니다. 예: "포장을 뜯었는데 환불되나요?"에서 FAQ-08(개봉 상품)이 상위 3건에 들지 않음. 주문번호가 있는 환불 문의는 판정 문장이 코드로 고정되어 있어 영향이 작습니다.
- **ChromaDB 갱신**: FAQ 개수가 바뀔 때만 자동으로 재색인합니다. 내용만 바꾼 경우에는 `chroma_cs_faq/`를 삭제해야 합니다.
- **데이터**: 주문 10건과 고객명은 시연용 가상 데이터입니다.

## 폴더 구조
`agent_core.py`(그래프·DB·Tool·답변 생성), `app.py`(Streamlit UI), `tests/test_cs_agent.py`(테스트), `pytest.ini`, `requirements.txt`, `docs/demo.md`(시연 순서), `docs/images/`(캡처 이미지)
