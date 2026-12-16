"""
cs_agent 핵심 로직
- LangGraph 조건 분기 + ChromaDB FAQ RAG + SQLite 주문 조회 + interrupt() 기반 승인(HITL)
- 실제 결제/환불 실행은 하지 않고, 안내와 판정까지만 처리합니다.
"""
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import TypedDict, Literal, Any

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

# ── ChromaDB 불러오기 (보안 정책으로 막힌 PC 대비) ─────────
# chromadb는 import할 때 grpc(텔레메트리용)를 함께 불러옵니다.
# 회사 PC처럼 애플리케이션 제어 정책이 grpc DLL을 차단하면 여기서 ImportError가 납니다.
# 이때 프로그램 전체가 멈추지 않도록, 실패하면 메모리 벡터 저장소로 자동 전환합니다.
try:
    from langchain_chroma import Chroma
    CHROMA_AVAILABLE = True          # ChromaDB 사용 가능
    CHROMA_IMPORT_ERROR = ""         # 실패 사유 없음
except (ImportError, OSError) as e:  # DLL 차단, 패키지 미설치 등
    Chroma = None
    CHROMA_AVAILABLE = False         # ChromaDB 사용 불가 → 메모리 저장소 사용
    CHROMA_IMPORT_ERROR = f"{type(e).__name__}: {e}"

# 실제로 사용 중인 벡터 저장소 이름 (get_retriever 실행 후 "chroma" 또는 "memory")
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
    ("FAQ-01", "delivery_inquiry", "출고는 결제 후 영업일 기준 1~3일 이내 진행되며 택배사 사정에 따라 지연될 수 있습니다."),
    ("FAQ-02", "delivery_inquiry", "배송지연 상태일 경우 물량·기상 요인 확인 후 안내드리며 2영업일 이상 지연 시 우선 확인합니다."),
    ("FAQ-03", "delivery_inquiry", "배송중 상태에서는 수령지 변경이 어렵고 반송 후 재주문이 필요할 수 있습니다."),
    ("FAQ-04", "delivery_inquiry", "송장번호는 집하 스캔 당일 저녁 또는 익일 오전에 조회됩니다."),
    ("FAQ-05", "delivery_inquiry", "부재중 시 문 앞 또는 경비실/무인택배함에 위탁 보관 후 알림이 발송됩니다."),
    ("FAQ-06", "refund_request", "단순 변심 환불은 수령 후 7일 이내 미개봉 상태일 때 신청 가능합니다."),
    ("FAQ-07", "refund_request", "수령 후 7일 경과 시 단순 변심 환불이 제한되며 예외 건은 담당자 승인이 필요합니다."),
    ("FAQ-08", "refund_request", "개봉·사용된 상품이나 건강식품·위생용품은 환불이 제한될 수 있습니다."),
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
    """FAQ를 벡터화해 저장하고, 저장된 개수가 FAQS와 다르면 자동으로 다시 만듭니다.
    ChromaDB를 쓸 수 없는 환경이면 InMemoryVectorStore(메모리 저장, 실행마다 새로 임베딩)를 씁니다."""
    global VECTOR_BACKEND  # 어떤 저장소를 썼는지 실행 로그에 남기기 위해 전역 변수 갱신
    embeddings = OpenAIEmbeddings(model="text-embedding-3-small")
    docs = [
        Document(page_content=text, metadata={"faq_id": fid, "cat": cat})
        for fid, cat, text in FAQS
    ]

    # 1) ChromaDB를 불러올 수 있으면 기존 방식 그대로 사용
    if CHROMA_AVAILABLE:
        vs = Chroma(
            collection_name="cs_faq",
            embedding_function=embeddings,
            persist_directory=str(persist_dir),
        )
        if len(vs.get()["ids"]) != len(docs):  # 비었거나 개수가 다르면 재색인
            vs.delete_collection()
            vs = Chroma.from_documents(
                documents=docs,
                embedding=embeddings,
                collection_name="cs_faq",
                persist_directory=str(persist_dir),
            )
        VECTOR_BACKEND = "chroma"
        return vs.as_retriever(search_kwargs={"k": 3})  # 상위 3건 검색

    # 2) ChromaDB를 못 쓰면 메모리 벡터 저장소 사용 (같은 임베딩, 코사인 유사도 검색)
    vs = InMemoryVectorStore.from_documents(documents=docs, embedding=embeddings)
    VECTOR_BACKEND = "memory"
    return vs.as_retriever(search_kwargs={"k": 3})  # 상위 3건 검색


# ── 그래프 생성 ───────────────────────────────────────────
def build_cs_graph():
    if not os.getenv("OPENAI_API_KEY", "").strip():
        raise RuntimeError("OPENAI_API_KEY가 설정되지 않았습니다. .env 파일을 확인하세요.")

    init_db(DB_PATH)
    retriever = get_retriever(CHROMA_DIR)
    llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)

    # 1) 의도 분류 + 주문번호 추출
    def classify_intent(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        msg = state["user_message"]
        m = re.search(r"ORD-\d{4}", msg.upper())  # LLM이 못 찾을 때를 대비한 정규식
        fallback_oid = m.group(0) if m else None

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
        oid = res.order_id or fallback_oid
        logs.append(f"[classify_intent] intent={res.intent}, order_id={oid}")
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
        return {"order_info": info, "trace_logs": logs}

    # 3) 환불 정책 판정 (Tool 호출)
    def evaluate_refund_policy(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        oid = state.get("order_id")
        if oid:
            result = check_refund_policy.invoke({"order_id": oid})
            logs.append(f"[tool] check_refund_policy(order_id={oid}) -> {result['decision']}")
        else:
            result = judge_refund(None)
            logs.append(f"[evaluate_refund_policy] 주문번호 없음 -> {result['decision']}")
        needs = result["decision"] in ("NEED_APPROVAL", "NOT_FOUND")  # 이 두 경우만 승인 필요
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
        decision = interrupt({
            "reason": "상담원 연결 또는 환불 정책 예외 승인",
            "user_message": state["user_message"],
            "order_info": state.get("order_info"),
            "refund_reason": state.get("refund_reason"),
        })
        dec = str(decision).strip().upper()
        if dec not in {"APPROVED", "REJECTED"}:
            dec = "REJECTED"  # 예상 밖의 값은 안전하게 반려 처리
        logs.append(f"[human_approval] decision={dec}")
        return {"approval_decision": dec, "trace_logs": logs}

    # 5) FAQ 검색 (RAG)
    def retrieve_faq(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        docs = retriever.invoke(state["user_message"])
        faq_list = [f"[{d.metadata.get('faq_id')}] {d.page_content}" for d in docs]
        # 검색 결과와 함께 사용한 벡터 저장소(chroma/memory)도 로그에 표시
        logs.append(
            f"[retrieve_faq] {len(faq_list)}건 검색 (backend={VECTOR_BACKEND}): "
            + ", ".join(d.metadata.get("faq_id", "?") for d in docs)
        )
        return {"faq_docs": faq_list, "trace_logs": logs}

    # 6) 최종 답변 생성
    def generate_response(state: CSState) -> dict:
        logs = list(state.get("trace_logs", []))
        prompt = ChatPromptTemplate.from_messages([
            ("system", (
                "당신은 고객센터 상담원입니다. 아래 제공된 정보만 근거로 한국어로 간결하고 정확하게 답변하세요.\n"
                "규칙:\n"
                "- 실제 결제/환불 처리는 하지 않으며 안내와 접수 결과만 알려줍니다.\n"
                "- 환불판정 사유가 있으면 그대로 따릅니다. 판정을 바꾸지 마세요.\n"
                "- 승인결과가 APPROVED이면 담당자가 승인해 접수되었다고, REJECTED이면 처리가 어렵다고 안내하세요.\n"
                "- 정보에 없는 내용은 추측하지 말고 상담원 연결을 안내하세요.\n\n"
                "문의유형: {intent}\n주문정보: {order_info}\n"
                "환불판정: {refund_decision}\n환불판정 사유: {refund_reason}\n"
                "승인결과: {approval_decision}\nFAQ:\n{faq_docs}"
            )),
            ("human", "{user_message}"),
        ])
        ans = (prompt | llm).invoke({
            "intent": state["intent"],
            "order_info": state.get("order_info") or "없음",
            "refund_decision": state.get("refund_decision") or "해당 없음",
            "refund_reason": state.get("refund_reason") or "해당 없음",
            "approval_decision": state.get("approval_decision") or "해당 없음",
            "faq_docs": "\n".join(state.get("faq_docs", [])),
            "user_message": state["user_message"],
        })
        logs.append("[generate_response] 응답 생성 완료")
        return {"final_response": ans.content, "trace_logs": logs}

    # ── 조건 분기 함수 ──
    def route_intent(state: CSState) -> str:
        if state["intent"] == "human_escalation":
            return "human_approval"
        if state["intent"] == "refund_request":
            return "lookup_order"
        return "retrieve_faq"  # 배송/계정 문의는 FAQ 검색

    def route_refund(state: CSState) -> str:
        return "human_approval" if state.get("needs_approval") else "retrieve_faq"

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
    g.add_edge("lookup_order", "evaluate_refund_policy")
    g.add_conditional_edges("evaluate_refund_policy", route_refund, {
        "human_approval": "human_approval",
        "retrieve_faq": "retrieve_faq",
    })
    g.add_edge("human_approval", "retrieve_faq")
    g.add_edge("retrieve_faq", "generate_response")
    g.add_edge("generate_response", END)

    # interrupt()를 쓰려면 체크포인터가 필요함
    return g.compile(checkpointer=InMemorySaver())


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
    thread_id = new_thread_id()
    out = graph.invoke(init_state(user_message), config={"configurable": {"thread_id": thread_id}})
    return thread_id, out


def resume_cs_graph(graph, thread_id: str, decision: str) -> dict[str, Any]:
    """승인 대기 중인 상담을 APPROVED/REJECTED로 재개합니다."""
    return graph.invoke(Command(resume=decision), config={"configurable": {"thread_id": thread_id}})
