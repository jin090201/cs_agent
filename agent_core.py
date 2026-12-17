"""
cs_agent 핵심 로직
- LangGraph 조건 분기 + ChromaDB FAQ RAG + SQLite 주문 조회 + interrupt() 기반 승인(HITL)
- 실제 결제/환불 실행은 하지 않고, 안내와 판정까지만 처리합니다.
"""
import hashlib  # (추가) FAQ 내용이 바뀌었는지 비교하는 해시값 계산용
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import TypedDict, Literal, Any

import openai  # (추가) OpenAI 오류 종류(인증 실패·한도 초과·연결 실패 등)를 구분하기 위해 사용
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.tools import tool
from langchain_core.vectorstores import InMemoryVectorStore  # ChromaDB를 못 쓸 때 쓰는 메모리 벡터 저장소
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import interrupt, Command

# ── ChromaDB 불러오기 (불러올 수 없는 환경 대비) ─────────
# chromadb는 import할 때 확장 모듈(DLL)을 함께 불러옵니다.
# 실행 환경에 따라 이 확장 모듈을 불러오지 못하면 여기서 ImportError가 납니다.
# 이때 프로그램 전체가 멈추지 않도록, 실패하면 메모리 벡터 저장소로 자동 전환합니다.
try:
    from langchain_chroma import Chroma
    CHROMA_AVAILABLE = True          # ChromaDB 사용 가능
    CHROMA_IMPORT_ERROR = ""         # 실패 사유 없음
except (ImportError, OSError) as e:  # DLL 차단, 패키지 미설치 등
    Chroma = None
    CHROMA_AVAILABLE = False         # ChromaDB 사용 불가 → 메모리 저장소 사용
    CHROMA_IMPORT_ERROR = f"{type(e).__name__}: {e}"

# 실제로 사용 중인 벡터 저장소 이름 (get_faq_store 실행 후 "chroma" 또는 "memory")
VECTOR_BACKEND = "unknown"

# ── 경로 설정 ─────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")  # .env의 OPENAI_API_KEY를 환경변수로 읽어옴

DB_PATH = BASE_DIR / "cs_orders.db"        # SQLite 파일(Git 제외)
CHROMA_DIR = BASE_DIR / "chroma_cs_faq"    # ChromaDB 저장 폴더(Git 제외)

# 문의 유형 4종
IntentType = Literal["delivery_inquiry", "refund_request", "account_policy", "human_escalation"]

# ── 가상 주문 10건 (주문번호, 고객명, 상품, 금액, 상태, 수령 후 경과일, 개봉여부) ──
ORDERS = [
    ("ORD-1001", "김민수", "무선 헤드폰", 189000, "배송중", 0, 0),
    ("ORD-1002", "이서연", "기계식 키보드", 115000, "배송완료", 2, 0),
    ("ORD-1003", "박지훈", "스테인리스 텀블러", 29000, "배송완료", 10, 0),
    ("ORD-1004", "최유진", "영양제 60정", 54000, "배송완료", 3, 1),
    ("ORD-1005", "정태현", "USB-C 멀티허브", 42000, "상품준비중", 0, 0),
    ("ORD-1006", "한지민", "울 코트", 245000, "배송완료", 5, 0),
    ("ORD-1007", "오도윤", "무선 마우스", 78000, "배송지연", 0, 0),
    ("ORD-1008", "강수아", "카드지갑", 63000, "배송완료", 14, 0),
    ("ORD-1009", "윤현우", "스마트 체중계", 49000, "배송완료", 1, 0),
    ("ORD-1010", "서다은", "디퓨저 세트", 38000, "취소완료", 0, 0),
]

# ── FAQ 20개 (ID, 분류, 내용) ────────────────────────────────
FAQS = [
    # (보강) '배송 며칠 걸리나요?' 같은 질문에 검색되도록 '배송 기간 안내' 문구 추가
    ("FAQ-01", "delivery_inquiry", "배송 기간 안내: 출고는 결제 후 영업일 기준 1~3일 이내 진행되며 택배사 사정에 따라 지연될 수 있습니다."),
    ("FAQ-02", "delivery_inquiry", "배송지연 상태일 경우 물량·기상 요인 확인 후 안내드리며 2영업일 이상 지연 시 우선 확인합니다."),
    ("FAQ-03", "delivery_inquiry", "배송중 상태에서는 수령지 변경이 어렵고 반송 후 재주문이 필요할 수 있습니다."),
    ("FAQ-04", "delivery_inquiry", "송장번호는 집하 스캔 당일 저녁 또는 익일 오전에 조회됩니다."),
    ("FAQ-05", "delivery_inquiry", "부재중 시 문 앞 또는 경비실/무인택배함에 위탁 보관 후 알림이 발송됩니다."),
    ("FAQ-06", "refund_request", "단순 변심 환불은 수령 후 7일 이내 미개봉 상태일 때 신청 가능합니다."),
    # (보강) '받은 지 열흘 됐는데 환불되나요?' 같은 질문에 검색되도록 '기간 경과 환불' 문구 추가
    ("FAQ-07", "refund_request", "기간 경과 환불: 수령 후 7일이 지나면 단순 변심 환불이 제한되며 예외 건은 담당자 승인이 필요합니다."),
    # (보강) '포장을 뜯었는데 환불되나요?' 같은 질문에 검색되도록 '개봉 상품 환불', '포장 개봉' 문구 추가
    ("FAQ-08", "refund_request", "개봉 상품 환불: 포장을 개봉했거나 사용한 상품, 건강식품·위생용품은 환불이 제한될 수 있습니다."),
    ("FAQ-09", "refund_request", "단순 변심 반품비는 고객 부담, 오배송·불량 등 판매자 귀책은 무료입니다."),
    ("FAQ-10", "refund_request", "환불금은 반품 검수 완료 후 영업일 기준 2~3일 이내 환원됩니다."),
    ("FAQ-11", "refund_request", "상품준비중 단계에서는 즉시 취소 및 전액 환불이 가능합니다."),
    ("FAQ-12", "refund_request", "미개봉 개별 상품에 한해 부분 반품·환불이 가능합니다."),
    ("FAQ-13", "account_policy", "회원 탈퇴는 마이페이지 > 계정 설정 > 회원 탈퇴에서 진행할 수 있습니다."),
    ("FAQ-14", "account_policy", "탈퇴 시 적립금과 쿠폰은 즉시 소멸되며 재가입 시 복구되지 않습니다."),
    ("FAQ-15", "account_policy", "탈퇴 후 30일간 동일 계정 정보로 재가입이 제한될 수 있습니다."),
    ("FAQ-16", "account_policy", "전자상거래법 등 관련 법령에 따른 거래 기록은 별도 보관 후 파기됩니다."),
    ("FAQ-17", "account_policy", "비밀번호는 로그인 화면의 비밀번호 재설정에서 인증 후 변경할 수 있습니다."),
    ("FAQ-18", "account_policy", "연락처·이메일 변경은 마이페이지 > 회원정보 수정에서 가능합니다."),
    ("FAQ-19", "account_policy", "비회원 주문은 주문번호와 주문 시 입력한 연락처/이메일로 조회합니다."),
    ("FAQ-20", "human_escalation", "상담원 연결 및 민원·예외 처리는 평일 09:00~18:00 운영되며 담당자 승인 절차를 거칩니다."),
]


# ── 그래프 상태 정의 ───────────────────────────────────────
class CSState(TypedDict):
    user_message: str                 # 고객 문의 원문
    order_id: str | None              # 추출된 주문번호
    intent: IntentType                # 분류된 문의 유형
    order_info: dict[str, Any] | None # SQLite 조회 결과
    faq_docs: list[str]               # RAG로 검색된 FAQ
    refund_decision: str | None       # 환불 판정 코드
    refund_reason: str | None         # 환불 판정 사유
    needs_approval: bool              # 담당자 승인 필요 여부
    approval_decision: str | None     # APPROVED / REJECTED
    trace_logs: list[str]             # 화면에 보여줄 실행 로그
    final_response: str               # 최종 답변


class IntentResult(BaseModel):
    """LLM 구조화 출력: 의도 분류 + 주문번호"""
    intent: IntentType = Field(description="문의 유형 4종 중 하나")
    order_id: str | None = Field(default=None, description="ORD-XXXX 형식 주문번호, 없으면 null")


# (추가) API 키 누락 전용 오류 종류
# 화면에서 이 오류만 안내 문장을 그대로 보여 주고, 그 밖의 오류는 원문 대신 종류별 안내(describe_error)를 보여 줌
class MissingApiKeyError(RuntimeError):
    """OPENAI_API_KEY가 없을 때 build_cs_graph가 내는 오류 (메시지는 직접 작성한 안내 문장)"""


# ── (추가) 주문번호 선택 (LLM 없이 동작하는 순수 함수 → 단위 테스트 가능) ──
# 'ORD-' + 숫자 4자리. 앞에 영문·숫자가 붙거나(XORD-1003) 뒤에 숫자가 더 있으면(ORD-10031) 주문번호로 보지 않음
# \b 대신 이렇게 쓰는 이유: 한글도 글자(\w)로 취급돼 'ORD-1003환불'에서 \b가 맞지 않기 때문
ORDER_ID_PATTERN = re.compile(r"(?<![A-Z0-9])ORD-\d{4}(?!\d)")


def pick_order_id(llm_order_id: str | None, message: str) -> str | None:
    """
    LLM이 추출한 주문번호와 문의 원문을 받아 최종 주문번호를 고릅니다.
    - LLM 값은 앞뒤 공백 제거 + 대문자로 바꾼 뒤 'ORD-숫자 4자리' 형식일 때만 사용 (예: 'ord-1003' → 'ORD-1003')
    - LLM 값이 없거나 형식이 틀리면 문의 원문에서 정규식으로 찾음
    - 둘 다 없으면 None
    """
    llm_oid = (llm_order_id or "").strip().upper()
    if re.fullmatch(r"ORD-\d{4}", llm_oid):  # 형식이 맞는 LLM 값 → 그대로 사용
        return llm_oid
    m = ORDER_ID_PATTERN.search((message or "").upper())  # LLM이 놓쳤거나 형식이 틀리면 원문에서 다시 찾음
    return m.group(0) if m else None


# ── (추가) 분기 판단 (조건 분기 함수와 실행 로그가 같은 판단을 쓰도록 한 곳에 둠) ──
# (추가) 주문 정보를 조회하는 문의 유형 (분기 판단과 답변 정보 조립이 같은 목록을 쓰도록 한 곳에 둠)
ORDER_LOOKUP_INTENTS = ("refund_request", "delivery_inquiry")


def next_step_after_intent(intent: str | None) -> str:
    """문의 유형별 다음 단계: 상담원 연결 → 담당자 승인, 환불·배송 → 주문 조회, 그 외(계정) → FAQ 검색"""
    if intent == "human_escalation":
        return "human_approval"
    # (수정) 배송 문의도 주문 정보를 조회함 (요구 사항: 배송 문의 → 주문 정보 조회 → 답변 생성)
    if intent in ORDER_LOOKUP_INTENTS:
        return "lookup_order"
    return "retrieve_faq"


# (추가) 주문 조회 후 다음 단계
def next_step_after_lookup(intent: str | None) -> str:
    """주문 조회 후 다음 단계: 환불 → 환불 정책 판정, 그 외(배송) → FAQ 검색 (승인 단계로 가지 않음)"""
    if intent == "refund_request":
        return "evaluate_refund_policy"
    return "retrieve_faq"


def next_step_after_refund(needs_approval: bool) -> str:
    """환불 판정 후 다음 단계: 승인 필요 → 담당자 승인, 아니면 → FAQ 검색"""
    return "human_approval" if needs_approval else "retrieve_faq"


# ── (추가) 답변 프롬프트에 넣을 정보 조립 (LLM 없이 동작하는 순수 함수 → 단위 테스트 가능) ──
def build_context(state: dict[str, Any]) -> str:
    """
    값이 있는 항목만 줄로 만듭니다. (예: 승인이 필요 없는 건은 승인결과 줄 자체를 넣지 않음)
    '승인결과: 해당 없음' 같은 줄이 있으면 LLM이 그 값을 답변에 옮겨 적기 때문입니다.
    """
    context_lines = [f"문의유형: {state.get('intent')}"]
    # (수정) 주문정보 줄은 실제로 주문을 조회한 환불·배송 문의에만 넣음 (배송 문의는 배송 상태를 답변에 반영)
    # 상담원·계정 문의는 주문 조회 단계를 거치지 않으므로, 주문번호가 있어도 '조회된 주문 없음'이라고 잘못 전하지 않게 함
    # 주문번호가 없는 문의는 조회를 하지 않았으므로 줄을 넣지 않음
    if state.get("order_id") and state.get("intent") in ORDER_LOOKUP_INTENTS:
        context_lines.append(f"주문정보: {state.get('order_info') or '조회된 주문 없음'}")
    if state.get("refund_decision"):  # 환불 문의일 때만 판정 표시
        context_lines.append(f"환불판정: {state['refund_decision']}")
        context_lines.append(f"환불판정 사유: {state.get('refund_reason') or ''}")
    if state.get("approval_decision"):  # 담당자 승인 단계를 거쳤을 때만 승인결과 표시
        context_lines.append(f"승인결과: {state['approval_decision']}")
    context_lines.append("FAQ:\n" + "\n".join(state.get("faq_docs", [])))
    return "\n".join(context_lines)


# ── SQLite ───────────────────────────────────────────────
def init_db(db_path: Path = DB_PATH) -> None:
    """orders 테이블을 만들고 가상 주문 10건을 넣습니다(이미 있으면 덮어씀)."""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                customer_name TEXT NOT NULL,
                item_name TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL,
                delivered_days_ago INTEGER NOT NULL,
                is_opened INTEGER NOT NULL
            )
        """)
        conn.executemany(
            "INSERT OR REPLACE INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)", ORDERS
        )
        conn.commit()
    finally:
        conn.close()  # 예외가 나도 연결은 반드시 닫음


def fetch_order(order_id: str, db_path: Path = DB_PATH) -> dict[str, Any] | None:
    """주문번호로 1건 조회. 없으면 None. (? 바인딩으로 SQL 인젝션 방지)"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


# ── 환불 정책 판정 (LLM 없이 동작하는 순수 함수 → 단위 테스트 가능) ──
def judge_refund(order: dict[str, Any] | None) -> dict[str, str]:
    """
    판정 코드
    - NOT_FOUND            : 주문 없음 → 담당자 확인(승인 필요)
    - ALREADY_CANCELED     : 이미 취소됨 → 안내만(승인 없음)
    - CANCEL_NOW           : 상품준비중 → 즉시 취소 가능(승인 없음)
    - RETURN_AFTER_DELIVERY: 배송중/배송지연 → 수령 후 반품 안내(승인 없음)
    - ELIGIBLE             : 배송완료 + 7일 이내 + 미개봉 → 환불 가능(승인 없음)
    - NEED_APPROVAL        : 그 외 → 예외 승인 필요
    """
    if not order:
        return {"decision": "NOT_FOUND", "reason": "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다."}

    status = order["status"]
    if status == "취소완료":
        return {"decision": "ALREADY_CANCELED", "reason": "이미 취소가 완료된 주문입니다."}
    if status == "상품준비중":
        return {"decision": "CANCEL_NOW", "reason": "상품준비중 단계라 즉시 취소 및 전액 환불이 가능합니다."}
    if status in ("배송중", "배송지연"):
        return {"decision": "RETURN_AFTER_DELIVERY",
                "reason": f"현재 {status} 상태입니다. 상품 수령 후 7일 이내 미개봉이면 반품·환불을 신청할 수 있습니다."}
    if status == "배송완료":
        if order["is_opened"] == 0 and order["delivered_days_ago"] <= 7:
            return {"decision": "ELIGIBLE", "reason": "수령 후 7일 이내 미개봉 상품이라 환불 가능합니다."}
        reasons = []
        if order["delivered_days_ago"] > 7:
            reasons.append(f"수령 후 {order['delivered_days_ago']}일이 지났습니다(7일 초과)")
        if order["is_opened"] == 1:
            reasons.append("개봉된 상품입니다")
        return {"decision": "NEED_APPROVAL", "reason": " / ".join(reasons) + ". 예외 처리는 담당자 승인이 필요합니다."}
    return {"decision": "NEED_APPROVAL", "reason": "알 수 없는 주문 상태라 담당자 확인이 필요합니다."}


# ── 고정 안내 문장 (LLM이 바꾸지 못하도록 코드로 확정) ──────────
# 승인/반려 결과별 문장. 환불 문의와 상담원 연결 문의의 표현을 나눕니다.
APPROVAL_NOTICE = {
    ("refund_request", "APPROVED"): "담당자 승인이 완료되어 요청이 접수되었습니다.",
    ("refund_request", "REJECTED"): "담당자 검토 결과 요청하신 처리는 어렵습니다.",
    ("human_escalation", "APPROVED"): "상담원 연결 요청이 승인되어 접수되었습니다.",
    ("human_escalation", "REJECTED"): "상담원 연결 요청은 현재 처리가 어렵습니다.",
}

# (추가) 배송 문의에서 주문 정보를 쓸 수 없을 때 답변 맨 앞에 붙일 고정 안내 (LLM이 배송 상태를 지어내지 않게 함)
DELIVERY_ORDER_ID_NOTICE = "배송 상태를 확인하려면 주문번호(예: ORD-1007)를 알려 주세요."            # 주문번호 없음
DELIVERY_NOT_FOUND_NOTICE = "주문 정보를 찾을 수 없습니다. 주문번호를 다시 확인해 주세요."          # 없는 주문

# (추가) 없는 주문(NOT_FOUND)을 담당자가 승인했을 때의 전용 문장
# 일반 환불 승인 문장('요청이 접수되었습니다')을 쓰면 없는 주문의 환불이 접수된 것처럼 읽히기 때문
NOT_FOUND_APPROVED_NOTICE = "담당자 승인으로 주문 확인 요청이 접수되었습니다."


# (추가) 담당자 화면에 보여 줄 승인 요청 정보 (LLM 없이 동작하는 순수 함수 → 단위 테스트 가능)
def build_approval_request(state: dict[str, Any]) -> dict[str, Any]:
    """승인이 필요한 사유를 경우별로 나누고, 문의 유형과 판정 코드를 함께 담습니다."""
    intent = state.get("intent")
    decision = state.get("refund_decision")
    if intent == "human_escalation":      # 상담원 연결 문의
        reason = "고객이 상담원 연결을 요청했습니다."
    elif decision == "NOT_FOUND":          # 주문번호는 있지만 주문이 없음
        reason = "주문 정보를 찾을 수 없어 담당자 확인이 필요합니다."
    elif decision == "NEED_APPROVAL":      # 7일 초과 또는 개봉 상품
        reason = "환불 정책 예외(수령 후 7일 초과 또는 개봉)라 담당자 승인이 필요합니다."
    else:                                  # 예상 밖 경우 (지금 흐름에서는 나오지 않음)
        reason = "담당자 확인이 필요한 문의입니다."
    return {
        "reason": reason,
        "intent": intent,                  # 문의 유형
        "refund_decision": decision,       # 환불 판정 코드 (상담원 연결이면 None)
        "user_message": state.get("user_message"),
        "order_info": state.get("order_info"),
        "refund_reason": state.get("refund_reason"),
    }


def split_sentences(text: str) -> list[str]:
    """문장 끝(. ! ? 와 줄바꿈) 기준으로 나눕니다. 앞뒤 공백·따옴표는 제거합니다."""
    pieces = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip().strip("\"'“”‘’ ") for p in pieces if p.strip().strip("\"'“”‘’ ")]


# 승인 전에 실행을 약속하는 표현 (예: '취소 처리하겠습니다') → 승인(APPROVED) 전에는 제거
# (수정) '연결'과 '~드리겠습니다' 추가: '상담원에게 연결해 드리겠습니다' 같은 약속도 걸러냄
# (수정) '확인'과 '~보겠습니다' 추가: '배송 상태를 확인해보겠습니다' 같은 약속도 걸러냄
PROMISE_PATTERN = re.compile(r"(접수|처리|진행|취소|환불|연결|확인)[^.!?]*(하겠습니다|드리겠습니다|보겠습니다)")

# (추가) 승인/반려 결과를 다른 말로 되풀이하는 문장 (예: '환불 요청이 승인되어 접수되었습니다')
# 확정 안내에 이미 결과 문장이 있으므로, 승인 단계를 거친 건에서는 제거
# (수정) '승인되어/승인되었으므로/승인이 완료' 같은 결과 표현도 결과 되풀이로 봄
#        ('승인 절차', '승인이 필요' 같은 FAQ 표현은 걸리지 않음)
OUTCOME_PATTERN = re.compile(
    r"(승인|검토)[^.!?]*(접수|어렵)|(접수|어렵)[^.!?]*(승인|검토)|승인(되|됐|이 완료)"
)


def clean_supplement(llm_text: str, notice: str, approval_decision: str | None) -> str:
    """
    LLM이 쓴 보충 설명에서 쓸모없는 문장을 코드로 걸러냅니다. (LLM 없이 동작하는 순수 함수)
    - 확정 안내와 겹치는 문장 (LLM이 확정 안내를 따라 쓰는 경우)
    - '없음' 같은 표시용 단어
    - 승인 전인데 '처리하겠습니다', '연결해 드리겠습니다'처럼 실행을 약속하는 문장
    - 승인/반려를 거친 건에서 결과를 다른 말로 되풀이하는 문장 (예: '승인되어 접수되었습니다')
    - 같은 문장의 반복
    """
    notice_sents = split_sentences(notice)  # 확정 안내를 문장 단위로 분리
    kept: list[str] = []
    for sent in split_sentences(llm_text):
        if sent.rstrip(".") in ("없음", "해당 없음"):  # 표시용 단어 제거
            continue
        if any(sent in ns or ns in sent for ns in notice_sents):  # 확정 안내와 겹치면 제거
            continue
        if approval_decision != "APPROVED" and PROMISE_PATTERN.search(sent):  # 승인 전 실행 약속 제거
            continue
        # (추가) 승인/반려를 거친 건: 결과를 다른 말로 되풀이하는 문장 제거
        if approval_decision and OUTCOME_PATTERN.search(sent):
            continue
        if sent in kept:  # 같은 문장 반복 제거
            continue
        kept.append(sent)
    return " ".join(kept)


def build_fixed_notice(state: dict[str, Any]) -> str:
    """
    답변 맨 앞에 그대로 붙일 확정 안내 문장을 만듭니다. (LLM 없이 동작하는 순수 함수)
    - 환불 판정이 있으면 judge_refund가 만든 판정 사유 문장을 그대로 사용
    - 승인 단계를 거쳤으면 승인/반려 결과 문장을 덧붙임
    - (추가) 배송 문의인데 주문번호가 없거나 없는 주문이면 주문번호 요청·확인 문장을 사용
    - 판정·승인이 없고 주문 정보가 있는 배송 문의, 계정 문의는 빈 문자열 → LLM이 FAQ로 전체 답변 작성
    """
    parts: list[str] = []
    # (추가) 배송 문의: 주문 정보를 쓸 수 없으면 코드로 고정한 안내를 앞에 둠 (승인 단계 없음)
    if state.get("intent") == "delivery_inquiry":
        if not state.get("order_id"):  # 주문번호 없음 → 주문번호 요청
            parts.append(DELIVERY_ORDER_ID_NOTICE)
        elif not state.get("order_info"):  # 주문번호는 있지만 조회 결과 없음 → 주문번호 확인 요청
            parts.append(DELIVERY_NOT_FOUND_NOTICE)
    if state.get("refund_reason"):  # 환불 판정 사유 (예: '상품준비중 단계라 즉시 취소 및 전액 환불이 가능합니다.')
        parts.append(state["refund_reason"])
    decision = state.get("approval_decision")
    if decision:  # 담당자 승인/반려를 거친 경우
        notice = APPROVAL_NOTICE.get((state.get("intent"), decision))
        # (추가) 없는 주문을 승인한 경우는 전용 문장 (반려는 기존 반려 문장 그대로)
        if decision == "APPROVED" and state.get("refund_decision") == "NOT_FOUND":
            notice = NOT_FOUND_APPROVED_NOTICE
        if notice is None:  # 예상 밖 조합이면 의도와 무관한 기본 문장 사용
            notice = "담당자 승인이 완료되었습니다." if decision == "APPROVED" else "담당자 검토 결과 처리가 어렵습니다."
        parts.append(notice)
    return " ".join(parts)


def should_skip_supplement(state: dict[str, Any]) -> bool:
    """
    (추가) LLM 보충 설명을 붙이지 않고 확정 안내만 답할지 정합니다. (LLM 없이 동작하는 순수 함수)
    - 없는 주문(NOT_FOUND)을 담당자가 승인한 경우에만 True
      → "접수되었습니다" 뒤에 LLM이 "확인 후 다시 문의해 달라"를 붙여 앞뒤가 어긋나는 문제를 막음
    - 반려(REJECTED)는 "다시 문의" 안내와 어긋나지 않으므로 기존처럼 보충 설명을 붙임
    """
    # 판정 코드가 '주문 없음'이고, 승인 결과가 '승인'일 때만 보충 생략
    return state.get("refund_decision") == "NOT_FOUND" and state.get("approval_decision") == "APPROVED"


# ── Agent가 호출하는 Tool 2개 ───────────────────────────────
@tool
def get_order(order_id: str) -> dict:
    """주문번호(ORD-XXXX)로 가상 주문 정보를 SQLite에서 조회합니다. 없으면 빈 딕셔너리를 돌려줍니다."""
    return fetch_order(order_id) or {}


@tool
def check_refund_policy(order_id: str) -> dict:
    """주문번호 기준으로 환불 정책을 판정합니다. decision(판정 코드)과 reason(사유)을 돌려줍니다."""
    return judge_refund(fetch_order(order_id))


# ── FAQ 검색기 (ChromaDB 우선, 안 되면 메모리 저장소) ──────
def get_retriever(persist_dir: Path = CHROMA_DIR):
    """기존 호환용: FAQ 벡터 저장소를 만들고 상위 3건을 찾는 검색기(retriever)를 돌려줍니다.
    현재 미사용: 그래프는 문의 유형별 필터가 되는 search_faq를 씁니다. 외부에서 쓸 수 있어 남겨 둡니다."""
    return get_faq_store(persist_dir).as_retriever(search_kwargs={"k": 3})  # 상위 3건 검색


def search_faq(store, query: str, intent: str | None, k: int = 3) -> list[Document]:
    """
    문의 유형(intent)과 같은 분류(cat)의 FAQ 안에서만 상위 k건을 찾습니다.
    - 예: 배송 문의는 배송 FAQ(FAQ-01~05) 안에서만 검색 → 엉뚱한 FAQ가 섞이는 것을 막음
    - 해당 분류에서 결과가 없으면 전체 FAQ에서 다시 검색합니다.
    """
    docs: list[Document] = []
    if intent:
        if isinstance(store, InMemoryVectorStore):
            # 메모리 저장소: 문서 하나씩 검사하는 함수로 필터
            docs = store.similarity_search(query, k=k, filter=lambda d: d.metadata.get("cat") == intent)
        else:
            # ChromaDB: 메타데이터 조건(dict)으로 필터
            docs = store.similarity_search(query, k=k, filter={"cat": intent})
    if not docs:  # 분류 필터 결과가 없거나 intent가 없으면 전체 검색
        docs = store.similarity_search(query, k=k)
    return docs


# (추가) FAQ 내용 전체의 해시값 (LLM 없이 동작하는 순수 함수 → 단위 테스트 가능)
def faq_fingerprint(faqs: list[tuple[str, str, str]] | None = None) -> str:
    """FAQ의 id·분류·문장을 모두 이어 붙여 해시를 만듭니다. 문장이 한 글자만 바뀌어도 값이 달라집니다.
    개수만 비교하면 FAQ 문장을 고쳐도 예전 임베딩이 남기 때문에, 이 값을 함께 비교해 재색인합니다."""
    rows = FAQS if faqs is None else faqs  # 인자가 없으면 현재 FAQ 20개 사용
    raw = "\n".join(f"{fid}|{cat}|{text}" for fid, cat, text in rows)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]  # 앞 16자리만 사용 (비교용으로 충분)


def get_faq_store(persist_dir: Path = CHROMA_DIR):
    """FAQ를 벡터화해 저장하고, 저장된 개수나 FAQ 내용(해시)이 FAQS와 다르면 자동으로 다시 만듭니다.
    (수정) ChromaDB 생성·재색인 중 오류가 나면 메모리 저장소로 전환합니다 (OpenAI 오류는 그대로 올려 보냄).
    ChromaDB를 쓸 수 없는 환경이면 InMemoryVectorStore(메모리 저장, 실행마다 새로 임베딩)를 씁니다.
    반환값: 벡터 저장소 객체 (search_faq에서 분류 필터 검색에 사용)"""
    global VECTOR_BACKEND  # 어떤 저장소를 썼는지 실행 로그에 남기기 위해 전역 변수 갱신
    embeddings = OpenAIEmbeddings(model="text-embedding-3-small")
    faq_hash = faq_fingerprint()  # (추가) 현재 FAQ 내용의 해시값
    docs = [
        # (수정) 메타데이터에 faq_hash를 함께 저장 → 다음 실행 때 FAQ 내용이 바뀌었는지 비교
        Document(page_content=text, metadata={"faq_id": fid, "cat": cat, "faq_hash": faq_hash})
        for fid, cat, text in FAQS
    ]

    # 1) ChromaDB를 불러올 수 있으면 기존 방식 그대로 사용
    if CHROMA_AVAILABLE:
        # (추가) 생성·조회·재색인 중 오류가 나도 앱이 멈추지 않도록 예외 처리 → 실패하면 메모리 저장소로 전환
        try:
            vs = Chroma(
                collection_name="cs_faq",
                embedding_function=embeddings,
                persist_directory=str(persist_dir),
            )
            stored = vs.get(include=["metadatas"])  # 저장된 문서 id와 메타데이터
            stored_hashes = {(m or {}).get("faq_hash") for m in stored["metadatas"]}
            # (수정) 비었거나 개수가 다르거나, FAQ 문장이 바뀌어 해시가 다르면 재색인
            if len(stored["ids"]) != len(docs) or stored_hashes != {faq_hash}:
                vs.delete_collection()
                vs = Chroma.from_documents(
                    documents=docs,
                    embedding=embeddings,
                    collection_name="cs_faq",
                    persist_directory=str(persist_dir),
                )
            VECTOR_BACKEND = "chroma"
            return vs  # 저장소 객체 반환 (검색은 search_faq / get_retriever에서)
        except openai.OpenAIError:
            # OpenAI 오류(키·한도·연결)는 메모리 저장소로 바꿔도 같은 오류가 나므로 그대로 올려 보냄 → 화면에서 종류별 안내
            raise
        except Exception as e:  # Chroma 저장소 파일 손상, 버전 차이 등
            print(f"[get_faq_store] ChromaDB 사용 실패 → 메모리 저장소로 전환: {type(e).__name__}")
            VECTOR_BACKEND = "memory(chroma 실패)"  # 실행 로그에서 전환 사실을 알 수 있게 표시
            return InMemoryVectorStore.from_documents(documents=docs, embedding=embeddings)

    # 2) ChromaDB를 못 쓰면 메모리 벡터 저장소 사용 (같은 임베딩, 코사인 유사도 검색)
    vs = InMemoryVectorStore.from_documents(documents=docs, embedding=embeddings)
    VECTOR_BACKEND = "memory"
    return vs  # 저장소 객체 반환 (검색은 search_faq / get_retriever에서)


# ── 그래프 생성 ───────────────────────────────────────────
def build_cs_graph():
    if not os.getenv("OPENAI_API_KEY", "").strip():
        # (수정) 전용 오류 종류로 내서, 화면이 이 안내 문장만 그대로 보여 줄 수 있게 함
        raise MissingApiKeyError("OPENAI_API_KEY가 설정되지 않았습니다. .env 파일을 확인하세요.")

    init_db(DB_PATH)
    faq_store = get_faq_store(CHROMA_DIR)  # FAQ 벡터 저장소 (문의 유형별 필터 검색에 사용)
    llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)

    # 1) 의도 분류 + 주문번호 추출
    def classify_intent(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        msg = state["user_message"]

        prompt = ChatPromptTemplate.from_messages([
            ("system", (
                "문의 의도를 4가지 중 하나로 분류하고 주문번호(ORD-XXXX)가 있으면 추출하세요.\n"
                "- delivery_inquiry: 배송/도착/송장/지연\n"
                "- refund_request: 환불/반품/취소/환불규정\n"
                "- account_policy: 회원가입/탈퇴/계정/개인정보\n"
                "- human_escalation: 상담원 연결/민원/예외처리"
            )),
            ("human", "{msg}"),
        ])
        res = (prompt | llm.with_structured_output(IntentResult)).invoke({"msg": msg})
        # (수정) LLM 값은 대문자·형식 검사 후 사용, 틀리거나 없으면 원문에서 정규식으로 다시 찾음
        oid = pick_order_id(res.order_id, msg)
        logs.append(f"[classify_intent] intent={res.intent}, order_id={oid}")
        # (추가) 분기 판단을 로그에 남김 (조건 분기 함수 route_intent와 같은 판단 함수 사용)
        logs.append(f"[route] intent={res.intent} -> {next_step_after_intent(res.intent)}")
        return {"intent": res.intent, "order_id": oid, "trace_logs": logs}

    # 2) 주문 조회 (Tool 호출)
    def lookup_order(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        oid = state.get("order_id")
        info = None
        if oid:
            info = get_order.invoke({"order_id": oid}) or None  # 빈 dict → None
            logs.append(f"[tool] get_order(order_id={oid}) -> found={bool(info)}")
        else:
            logs.append("[tool] get_order 호출 안 함: 주문번호 없음")
        # (추가) 주문 조회 뒤 어디로 가는지 로그 (조건 분기 함수와 같은 판단 함수 사용)
        logs.append(f"[route] intent={state.get('intent')} -> {next_step_after_lookup(state.get('intent'))}")
        return {"order_info": info, "trace_logs": logs}

    # 3) 환불 정책 판정 (Tool 호출)
    def evaluate_refund_policy(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        oid = state.get("order_id")
        if oid:
            result = check_refund_policy.invoke({"order_id": oid})
            logs.append(f"[tool] check_refund_policy(order_id={oid}) -> {result['decision']}")
        else:
            # (수정) 주문번호가 없으면 '주문 없음(NOT_FOUND)'으로 승인 대기에 보내지 않고,
            #        주문번호를 알려 달라고 안내만 함 (승인 불필요). judge_refund 규칙은 그대로 둠
            result = {
                "decision": "NEED_ORDER_ID",
                "reason": "환불 가능 여부를 확인하려면 주문번호(예: ORD-1002)가 필요합니다. 주문번호와 함께 다시 문의해 주세요.",
            }
            logs.append(f"[evaluate_refund_policy] 주문번호 없음 -> {result['decision']}")
        needs = result["decision"] in ("NEED_APPROVAL", "NOT_FOUND")  # 이 두 경우만 승인 필요
        # (추가) 승인 필요 여부와 다음 단계를 로그에 남김
        # interrupt로 멈춘 노드의 로그는 저장되지 않으므로, 승인 대기 중에도 승인 단계로 간 사실이 이 줄로 보임
        logs.append(f"[route] needs_approval={needs} -> {next_step_after_refund(needs)}")
        return {
            "refund_decision": result["decision"],
            "refund_reason": result["reason"],
            "needs_approval": needs,
            "trace_logs": logs,
        }

    # 4) 담당자 승인 (interrupt로 일시 정지 → Command(resume=...)로 재개)
    def human_approval(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        logs.append("[human_approval] 승인 대기 중 (interrupt)")
        # (수정) 고정 사유 대신 경우별 사유·문의 유형·판정 코드를 담당자 화면에 보여 줌
        decision = interrupt(build_approval_request(state))
        dec = str(decision).strip().upper()
        if dec not in {"APPROVED", "REJECTED"}:
            dec = "REJECTED"  # 예상 밖의 값은 안전하게 반려 처리
        logs.append(f"[human_approval] decision={dec}")
        return {"approval_decision": dec, "trace_logs": logs}

    # 5) FAQ 검색 (RAG)
    def retrieve_faq(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        # 문의 유형(intent)과 같은 분류의 FAQ 안에서 상위 3건 검색 (없으면 전체 검색)
        docs = search_faq(faq_store, state["user_message"], state.get("intent"), k=3)
        faq_list = [f"[{d.metadata.get('faq_id')}] {d.page_content}" for d in docs]
        # 검색 결과와 함께 사용한 벡터 저장소(chroma/memory)와 분류 필터도 로그에 표시
        logs.append(
            f"[retrieve_faq] {len(faq_list)}건 검색 (backend={VECTOR_BACKEND}, cat={state.get('intent')}): "
            + ", ".join(d.metadata.get("faq_id", "?") for d in docs)
        )
        return {"faq_docs": faq_list, "trace_logs": logs}

    # 6) 최종 답변 생성
    def generate_response(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))

        # ── 프롬프트에 넣을 정보 조립 ──
        # (수정) 조립 규칙을 순수 함수 build_context로 옮김 (값이 없는 항목은 줄 자체를 넣지 않음, 단위 테스트 가능)
        context = build_context(state)

        # ── 확정 안내 문장 (코드로 고정, LLM이 바꾸지 못함) ──
        notice = build_fixed_notice(state)
        # (추가) 없는 주문 승인 건은 LLM을 부르지 않고 확정 안내만으로 답변 (앞뒤가 어긋나는 보충 설명 방지, API 호출 1회 절약)
        if notice and should_skip_supplement(state):
            logs.append("[generate_response] 확정 안내만 (보충 생략: 없는 주문 승인)")
            return {"final_response": notice, "trace_logs": logs}
        if notice:
            # 판정·승인 결과가 있으면: 확정 안내는 코드가 답변 맨 앞에 붙이고, LLM은 보충 설명만 작성
            mode = (
                f"[작성 방식] 다음 확정 안내는 답변 맨 앞에 그대로 붙어 고객에게 전달됩니다: \"{notice}\"\n"
                "확정 안내를 반복하거나 바꾸지 말고, FAQ에서 고객에게 도움이 되는 보충 정보만 1~2문장으로 쓰세요. "
                "보충할 내용이 없으면 '없음'이라고만 쓰세요."
            )
        else:
            # 배송·계정 문의처럼 판정·승인이 없으면: 기존처럼 LLM이 FAQ로 전체 답변 작성
            mode = "[작성 방식] FAQ를 근거로 고객 문의에 대한 전체 답변을 작성하세요."

        prompt = ChatPromptTemplate.from_messages([
            ("system", (
                "당신은 고객센터 상담원입니다. 아래 제공된 정보만 근거로 한국어로 간결하고 정확하게 답변하세요.\n"
                "규칙:\n"
                # (수정) 기존 '안내와 접수 결과만 알려줍니다'가 승인 없는 건에도 '접수'를 쓰게 만들어 문구 변경
                "- 실제 결제/환불 처리는 하지 않으며, '접수'는 승인결과가 APPROVED일 때만 안내합니다.\n"
                "- 환불판정 사유가 있으면 그대로 따릅니다. 판정을 바꾸지 마세요.\n"
                # (수정) 반려 시 '환불 판정이 REJECTED'처럼 판정과 승인결과를 섞지 않도록 문구 구체화
                "- 승인결과가 APPROVED이면 담당자가 승인해 접수되었다고, "
                "REJECTED이면 '담당자 검토 결과 처리가 어렵다'고 안내하세요. "
                "APPROVED·REJECTED 같은 코드 값은 답변에 그대로 쓰지 마세요.\n"
                # (추가) FAQ에 없는 기간·숫자(예: '2~7일')를 지어내지 않도록 하는 규칙
                "- 기간·금액·횟수 등 숫자는 FAQ와 주문정보에 있는 값만 쓰세요.\n"
                # 승인이 필요 없는 건(예: ELIGIBLE)에서 LLM이 승인 이야기를 지어내지 않도록 추가한 규칙
                # 참고: 지금은 승인결과가 없으면 그 줄 자체를 빼므로 '해당 없음'이 나오는 경우는 없음.
                # '승인결과 줄이 없으면'으로 바꿔 보니 상담원 연결 약속·판정 코드 노출이 늘어 원래 문구를 유지함
                "- 승인결과가 '해당 없음'이면 승인이나 담당자 검토에 대해 언급하지 마세요.\n"
                # 정보에 없는 후속 절차(예: '담당자가 처리할 예정')를 만들어내지 않도록 추가한 규칙
                "- 제공된 정보에 없는 후속 절차(담당자 처리 예정 등)를 지어내지 마세요.\n"
                # 승인 전에는 실행을 약속하지 않도록 추가한 규칙 (실제 환불 실행은 범위 밖)
                "- 승인결과가 APPROVED가 아니면 '접수하겠습니다', '처리하겠습니다'처럼 실행을 약속하지 말고 "
                "'가능합니다' 수준으로 안내하세요.\n"
                "- 정보에 없는 내용은 추측하지 말고 상담원 연결을 안내하세요.\n\n"
                "{mode}\n\n"
                "{context}"
            )),
            ("human", "{user_message}"),
        ])
        ans = (prompt | llm).invoke({
            "mode": mode,                        # 작성 방식 (보충만 / 전체 답변)
            "context": context,                  # 위에서 조립한 정보 (빈 항목 제외)
            "user_message": state["user_message"],
        })
        llm_text = ans.content.strip()

        if notice:
            # 확정 안내 + LLM 보충 설명을 합침.
            # 보충 설명은 clean_supplement로 반복·'없음'·승인 전 실행 약속 문장을 걸러낸 뒤 사용
            supplement = clean_supplement(llm_text, notice, state.get("approval_decision"))
            final = f"{notice} {supplement}".strip()
            logs.append(f"[generate_response] 확정 안내 + 보충 설명 (보충={'있음' if supplement else '없음'})")
        else:
            # (수정) 배송·계정 답변에도 같은 정리 적용: '연결해 드리겠습니다'처럼 실제로 하지 않는 약속 문장 제거
            #        (확정 안내가 없으므로 notice는 빈 문자열, 승인 단계도 없으므로 None)
            final = clean_supplement(llm_text, "", None)
            if not final:  # 모든 문장이 걸러져 답변이 비면, 빈 답변 대신 LLM 원문을 그대로 사용
                final = llm_text
            logs.append("[generate_response] 응답 생성 완료")
        return {"final_response": final, "trace_logs": logs}

    # ── 조건 분기 함수 ──
    # (수정) 판단 규칙은 next_step_after_intent / next_step_after_lookup / next_step_after_refund에 두고, 실행 로그도 같은 함수를 씀
    def route_intent(state: CSState) -> str:
        # 상담원 연결 → human_approval, 환불·배송 → lookup_order, 계정 → retrieve_faq
        return next_step_after_intent(state["intent"])

    # (추가) 주문 조회 후 분기: 환불 → evaluate_refund_policy, 배송 → retrieve_faq
    def route_lookup(state: CSState) -> str:
        return next_step_after_lookup(state.get("intent"))

    def route_refund(state: CSState) -> str:
        # 승인 필요 → human_approval, 아니면 → retrieve_faq
        return next_step_after_refund(bool(state.get("needs_approval")))

    # ── 그래프 조립 ──
    g = StateGraph(CSState)
    g.add_node("classify_intent", classify_intent)
    g.add_node("lookup_order", lookup_order)
    g.add_node("evaluate_refund_policy", evaluate_refund_policy)
    g.add_node("human_approval", human_approval)
    g.add_node("retrieve_faq", retrieve_faq)
    g.add_node("generate_response", generate_response)

    g.add_edge(START, "classify_intent")
    g.add_conditional_edges("classify_intent", route_intent, {
        "human_approval": "human_approval",
        "lookup_order": "lookup_order",
        "retrieve_faq": "retrieve_faq",
    })
    # (수정) 고정 연결 → 조건 분기 (배송 문의는 환불 판정 없이 FAQ 검색으로)
    g.add_conditional_edges("lookup_order", route_lookup, {
        "evaluate_refund_policy": "evaluate_refund_policy",
        "retrieve_faq": "retrieve_faq",
    })
    g.add_conditional_edges("evaluate_refund_policy", route_refund, {
        "human_approval": "human_approval",
        "retrieve_faq": "retrieve_faq",
    })
    g.add_edge("human_approval", "retrieve_faq")
    g.add_edge("retrieve_faq", "generate_response")
    g.add_edge("generate_response", END)

    # interrupt()를 쓰려면 체크포인터가 필요함
    return g.compile(checkpointer=InMemorySaver())


# ── (추가) 입력 검사와 오류 안내 (LLM 없이 동작하는 순수 함수) ──────
MAX_MESSAGE_LENGTH = 200  # 문의 최대 글자 수 (필수 요구 사항 외 추가 기능: 챗봇처럼 한 번에 한 문의만 짧게 받기 위함. 예시 문의는 20~30자)


def validate_message(message: str | None) -> str | None:
    """문의 입력을 검사합니다. 문제가 있으면 안내 문장을, 없으면 None을 돌려줍니다."""
    text = (message or "").strip()  # None이 들어와도 빈 문자열로 처리
    if not text:  # 빈 입력 또는 공백만 있는 입력
        return "문의 내용을 입력하세요."
    if len(text) > MAX_MESSAGE_LENGTH:  # 너무 긴 입력
        return f"문의는 {MAX_MESSAGE_LENGTH}자 이내로 입력하세요. (현재 {len(text)}자)"
    return None  # 문제 없음


def describe_error(e: Exception) -> str:
    """
    오류 종류별로 사용자에게 보여 줄 한국어 안내 문장을 돌려줍니다.
    오류 원문(영어 메시지, 키 일부 등)은 화면에 보여 주지 않습니다.
    주의: 하위 종류(예: 시간 초과)를 상위 종류(연결 실패)보다 먼저 검사해야 합니다.
    """
    if isinstance(e, ValueError):  # 입력 검사에서 낸 오류 → 검사 문장 그대로
        return str(e)
    if isinstance(e, (openai.AuthenticationError, openai.PermissionDeniedError)):  # 키 오류·권한 없음
        return "API 키가 올바르지 않거나 권한이 없습니다. .env의 OPENAI_API_KEY를 확인하세요."
    if isinstance(e, openai.RateLimitError):  # 요청 한도 초과 (크레딧 부족도 이 종류로 옴)
        if getattr(e, "code", None) == "insufficient_quota":  # 크레딧(사용 한도) 부족
            return "OpenAI 사용 한도(크레딧)가 부족합니다. 결제 설정을 확인하세요."
        return "요청이 많아 잠시 처리할 수 없습니다. 잠시 후 다시 시도하세요."
    if isinstance(e, openai.APITimeoutError):  # 시간 초과 (연결 실패의 하위 종류라 먼저 검사)
        return "응답 시간이 초과되었습니다. 잠시 후 다시 시도하세요."
    if isinstance(e, openai.APIConnectionError):  # 네트워크 연결 실패
        return "OpenAI 서버에 연결할 수 없습니다. 네트워크(프록시·방화벽)를 확인하세요."
    if isinstance(e, openai.InternalServerError):  # OpenAI 쪽 서버 오류
        return "OpenAI 서버에 일시적인 문제가 있습니다. 잠시 후 다시 시도하세요."
    # 그 밖의 오류: 원문 대신 오류 종류 이름만 보여 줌
    return f"처리 중 예상하지 못한 오류가 발생했습니다. (오류 종류: {type(e).__name__})"


# ── 실행 보조 함수 ─────────────────────────────────────────
def new_thread_id() -> str:
    """요청마다 새 대화 ID를 만들어 이전 대화/승인 대기와 섞이지 않게 함."""
    return f"t-{uuid.uuid4().hex[:8]}"


def init_state(user_message: str) -> dict[str, Any]:
    return {
        "user_message": user_message,
        "order_id": None,
        "intent": "account_policy",
        "order_info": None,
        "faq_docs": [],
        "refund_decision": None,
        "refund_reason": None,
        "needs_approval": False,
        "approval_decision": None,
        "trace_logs": [],
        "final_response": "",
    }


def start_cs_graph(graph, user_message: str) -> tuple[str, dict[str, Any]]:
    """새 thread_id로 상담을 시작하고 (thread_id, 결과)를 돌려줍니다."""
    # (추가) 화면을 거치지 않고 직접 호출해도 잘못된 입력은 그래프 실행 전에 막음 (API 호출 없음)
    problem = validate_message(user_message)
    if problem:
        raise ValueError(problem)
    thread_id = new_thread_id()
    out = graph.invoke(init_state(user_message), config={"configurable": {"thread_id": thread_id}})
    return thread_id, out


def resume_cs_graph(graph, thread_id: str, decision: str) -> dict[str, Any]:
    """승인 대기 중인 상담을 APPROVED/REJECTED로 재개합니다."""
    return graph.invoke(Command(resume=decision), config={"configurable": {"thread_id": thread_id}})
