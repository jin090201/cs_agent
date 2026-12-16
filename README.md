# cs_agent: AI 고객 상담 및 민원 처리 시스템

LangGraph 조건 분기, ChromaDB FAQ RAG(20개), SQLite 가상 주문(10건), `interrupt()` Human-in-the-Loop를 결합한 고객 상담 Agent입니다.
실제 결제·환불은 실행하지 않고, 안내와 판정, 승인 흐름까지만 구현했습니다.

## 처리 흐름
```text
classify_intent ─┬─ refund_request ─> lookup_order(Tool) ─> evaluate_refund_policy(Tool) ─┬─ 승인 필요 ─> human_approval ─┐
                 ├─ human_escalation ────────────────────────────────────────────────────> human_approval ──────────────┤
                 └─ delivery/account ─────────────────────────────────────────────────────┴─ 승인 불필요 ──────────────┴─> retrieve_faq ─> generate_response
```

## 환불 판정 규칙
| 주문 상태 | 판정 | 승인 |
|---|---|---|
| 상품준비중 | 즉시 취소 가능 | 불필요 |
| 배송중 / 배송지연 | 수령 후 반품 안내 | 불필요 |
| 배송완료 + 7일 이내 + 미개봉 | 환불 가능 | 불필요 |
| 배송완료 + 7일 초과 또는 개봉 | 예외 처리 | **필요** |
| 취소완료 | 이미 취소됨 안내 | 불필요 |
| 주문 없음 | 담당자 확인 | **필요** |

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
FAQ 내용을 수정했다면 `chroma_cs_faq/` 폴더를 삭제한 뒤 다시 실행하세요.

### 보안 정책으로 ChromaDB가 막힌 PC
chromadb는 import될 때 grpc를 함께 불러옵니다. 회사 PC처럼 애플리케이션 제어 정책이 grpc DLL을 차단하면 ChromaDB를 쓸 수 없습니다.
이때는 LangChain `InMemoryVectorStore`로 **자동 전환**되며, 검색 방식(OpenAI 임베딩 + 코사인 유사도, 상위 3건)은 같습니다.
- 사용 중인 저장소는 실행 로그의 `[retrieve_faq] ... (backend=chroma 또는 memory)`에서 확인할 수 있습니다.
- 메모리 저장소는 디스크에 저장하지 않으므로 실행할 때마다 FAQ 20개를 다시 임베딩합니다(소액 비용).

### LangGraph 버전 고정 이유
`langgraph-sdk` 0.4.16부터 쓰는 `meteorjson` DLL도 같은 정책으로 차단되어, `orjson`을 쓰는 `langgraph==1.3.1`, `langgraph-sdk==0.4.15`로 고정했습니다(langgraph 1.3.2부터는 sdk 0.4.16 이상을 요구함).
- 확인 환경(2026-12-16): Windows 11, Python 3.12.10, langgraph 1.3.1, langgraph-sdk 0.4.15, langchain 1.7.0, langchain-openai 1.8.10, streamlit 1.68.0, pytest 9.2.0 → `pytest -v` 18건 통과(통합 6건 포함, backend=memory)

## 샘플 문의
- `ORD-1002 환불하고 싶어요.` : 환불 가능
- `ORD-1003 환불 가능할까요?` : 10일 경과, 승인 대기
- `ORD-1005 취소하고 싶어요.` : 즉시 취소 가능
- `ORD-1010 환불해 주세요.` : 이미 취소됨 안내
- `상담원 연결해 주세요.` : 승인 대기

## 폴더 구조
`agent_core.py`(그래프·DB·Tool), `app.py`(Streamlit UI), `tests/test_cs_agent.py`(테스트), `pytest.ini`, `requirements.txt`
