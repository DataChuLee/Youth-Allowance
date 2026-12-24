import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Literal

from langchain_core.documents import Document
from langgraph.graph import END, StateGraph

from app.api.schemas import ChatResponse, Source
from app.core.config import Settings, get_settings
from app.core.errors import IndexMissingError, RetrievalUnavailableError
from app.core.llm import llm_stage, log_llm_failure
from app.graph.state import GraphState
from app.rag.blocker_check import ConfirmBlockers, create_blocker_confirmer
from app.rag.cache import get_query_cache
from app.rag.evidence import GradeEvidence, grade_evidence as grade_pdf_evidence
from app.rag.generation import (
    build_blocked_answer,
    build_fallback_answer,
    build_general_answer,
    generate_pdf_answer,
    generate_policy_context_answer,
    stream_pdf_answer,
    stream_policy_context_answer,
)
from app.rag.intent import ClassifyIntent, create_intent_classifier, normalize_intent_decision
from app.rag.models import EvidenceDecision, IntentDecision
from app.rag.policy import build_policy_evidence_queries, resolve_policy_decision
from app.rag.query_planner import build_search_queries
from app.rag.retrieval import (
    RetrieveDocuments,
    retrieve_pdf_documents_with_ensemble,
    retrieve_with_queries,
    search_cache_key,
    track_search_failures,
)
from app.rag.sources import document_to_source
from app.rules.answer import build_rule_answer, rule_sources
from app.rules.mapper import RuleMatch, create_rule_mapper, resolve_match

logger = logging.getLogger(__name__)

DEFAULT_MIN_SIMILARITY_SCORE = 0.2

PlanSearchQueries = Callable[[str], list[str]]
MapRules = Callable[[str], RuleMatch]
BuildCacheKey = Callable[[str], str]
GenerateAnswer = Callable[[str, list[Document]], str]
GeneratePolicyAnswer = Callable[[str, list[Document]], str]
IntentRouteName = Literal["general_answer", "rag"]
RouteName = Literal["blocked", "insufficient", "answerable"]
AnswerStatus = Literal[
    "general_answer",
    "answered_from_pdf",
    "insufficient_pdf_evidence",
    "blocked_by_policy",
]


def augment_question_with_history(question: str, history: list[dict]) -> str:
    """이전 대화를 질문 앞에 붙여 멀티턴 컨텍스트를 제공한다."""
    if not history:
        return question
    recent = history[-4:]  # 최대 2턴(4메시지)
    lines = "\n".join(
        f"{'사용자' if m.get('role') == 'user' else '챗봇'}: {m.get('content', '')}"
        for m in recent
    )
    return f"[이전 대화]\n{lines}\n\n[현재 질문]\n{question}"


def _sources_for(state: GraphState, documents: list[Document]) -> list[Source]:
    """답변 근거 문서를 검색 점수가 붙은 출처 목록으로 바꾼다."""
    scores = {
        str(item.document.metadata["chunk_id"]): item.score
        for item in state.retrieved_documents
        if item.document.metadata.get("chunk_id")
    }
    return [document_to_source(doc, scores.get(str(doc.metadata.get("chunk_id", "")), 0.0)) for doc in documents]


def _finish(
    state: GraphState,
    answer: str,
    status: AnswerStatus,
    sources: list[Source] | None = None,
) -> GraphState:
    """답변을 확정하고 대화에 이번 문답을 더한다. 외부 확인은 근거가 부족할 때만 필요하다."""
    state.answer = answer
    state.sources = sources or []
    state.status = status
    state.needs_external_search = status == "insufficient_pdf_evidence"
    state.messages = state.messages + [
        {"role": "user", "content": state.question},
        {"role": "assistant", "content": state.answer},
    ]
    return state


def _insufficient_evidence(reason: str) -> EvidenceDecision:
    return EvidenceDecision(is_sufficient=False, support_level="insufficient", reason=reason, source_chunk_ids=[])


@dataclass(frozen=True)
class ChatGraphDependencies:
    classify_intent: ClassifyIntent
    plan_search_queries: PlanSearchQueries
    retrieve_documents: RetrieveDocuments
    grade_evidence: GradeEvidence | None
    confirm_blockers: ConfirmBlockers | None
    generate_answer: GenerateAnswer
    generate_policy_answer: GeneratePolicyAnswer
    settings: Settings
    use_query_expansion: bool
    use_policy_context_generation: bool
    map_rules: MapRules | None = None
    # None이면 검색 캐시를 쓰지 않는다.
    build_cache_key: BuildCacheKey | None = None


@dataclass(frozen=True)
class PreparedChatStream:
    chunks: Iterator[str]
    sources: list[Source]
    status: AnswerStatus
    needs_external_search: bool
    intent: Literal["general_answer", "rag"]


def documents_from_state(state: GraphState) -> list[Document]:
    return [item.document for item in state.retrieved_documents]


def assess_evidence(
    state: GraphState,
    min_similarity_score: float = DEFAULT_MIN_SIMILARITY_SCORE,
) -> GraphState:
    best = max(state.retrieved_documents, key=lambda item: item.score, default=None)
    if best is None or best.score < min_similarity_score:
        reason = "검색된 PDF 청크가 없습니다." if best is None else "검색 점수가 최소 기준보다 낮습니다."
        state.evidence = _insufficient_evidence(reason)
        state.status = "insufficient_pdf_evidence"
        state.needs_external_search = True
        state.answer = ""
        state.sources = []
        return state

    chunk_id = str(best.document.metadata["chunk_id"])
    state.evidence = EvidenceDecision(
        is_sufficient=True,
        support_level="direct",
        reason="상위 검색 청크가 최소 검색 점수 기준을 통과했습니다.",
        source_chunk_ids=[chunk_id],
    )
    state.status = "answered_from_pdf"
    state.needs_external_search = False
    return state


def select_evidence_documents(state: GraphState) -> list[Document]:
    source_chunk_ids = state.policy.source_chunk_ids or state.evidence.source_chunk_ids
    allowed = set(source_chunk_ids)
    return [
        item.document
        for item in state.retrieved_documents
        if str(item.document.metadata.get("chunk_id")) in allowed
    ]


def fallback_no_answer(state: GraphState) -> GraphState:
    return _finish(state, build_fallback_answer(), "insufficient_pdf_evidence")


def classify_intent_node(classify_intent: ClassifyIntent) -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        try:
            decision = normalize_intent_decision(classify_intent(state.question))
        except Exception as exc:
            log_llm_failure(logger, "의도 분류", exc)
            decision = IntentDecision(intent="rag", reason="classifier failed")
        state.intent = decision.intent
        return state

    return node


def route_intent(state: GraphState) -> IntentRouteName:
    return state.intent


def general_answer_node() -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        state.intent = "general_answer"
        return _finish(state, build_general_answer(state.question), "general_answer")

    return node


def resolve_rules_node(map_rules: MapRules) -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        try:
            match = map_rules(state.question)
            verdict = resolve_match(match)
        except Exception as exc:
            # 규칙 연결은 판정 정확도를 높이는 단계라 실패하면 기존 RAG 경로로 답한다.
            log_llm_failure(logger, "규칙 연결", exc)
            return state
        if verdict.verdict != "unclear":
            state.rule_verdict = verdict
            state.rule_domain = match.domain
        return state

    return node


def route_rules(state: GraphState) -> Literal["rule", "rag"]:
    return "rule" if state.rule_verdict is not None else "rag"


def generate_rule_answer_node() -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        verdict = state.rule_verdict
        status = "blocked_by_policy" if verdict.verdict == "prohibited" else "answered_from_pdf"
        return _finish(state, build_rule_answer(verdict, state.rule_domain), status, rule_sources(verdict))

    return node


def plan_queries_node(plan_search_queries: PlanSearchQueries) -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        policy_queries = build_policy_evidence_queries(state.question)
        if policy_queries:
            # 명시적 제한 질문은 LLM query planner까지 호출하지 않는다. 원문 제한 조항을
            # 바로 검색해 근거가 있을 때만 차단하므로 지연과 토큰 사용을 함께 줄인다.
            # 이 경로에서는 사용자 표현보다 규정 용어의 lexical match를 우선한다.
            state.search_queries = policy_queries
            return state
        try:
            state.search_queries = plan_search_queries(state.question)
        except Exception as exc:
            # Query planner는 검색 품질 개선 단계이므로 실패해도 원 질문 검색으로 계속 진행한다.
            log_llm_failure(logger, "검색어 생성", exc)
            state.search_queries = [state.question]
            state.query_planning_failed = True
        # 정책 제한 신호는 LLM planner 결과와 무관하게 원문 규정 표현으로 한 번 더 검색한다.
        state.search_queries = list(dict.fromkeys(state.search_queries))
        return state

    return node


def retrieve_pdf_node(
    retrieve_documents: RetrieveDocuments,
    settings: Settings,
    use_query_expansion: bool,
    build_cache_key: BuildCacheKey | None = None,
) -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        try:
            # 키를 만들려면 인덱스가 필요하다. 인덱스를 읽지 못하면 캐시도 쓰지 않는다.
            cache = get_query_cache() if build_cache_key else None
            cache_key = build_cache_key(state.question) if build_cache_key else ""
            cached = cache.get(cache_key) if cache else None
            if cached is not None:
                state.retrieved_documents = cached
                return state

            with track_search_failures() as failures:
                if use_query_expansion:
                    search_queries = state.search_queries or [state.question]
                    state.retrieved_documents = retrieve_with_queries(
                        state.question,
                        search_queries,
                        retrieve_documents=retrieve_documents,
                        max_docs=max(settings.retrieval_top_k, 8),
                        per_query_k=settings.retrieval_top_k,
                    )
                else:
                    state.retrieved_documents = retrieve_documents(state.question)
        except (IndexMissingError, RetrievalUnavailableError) as exc:
            state.retrieved_documents = []
            state.evidence = _insufficient_evidence(str(exc))
            return state

        # 검색어 생성이나 일부 검색이 실패한 결과를 저장하면 장애가 풀린 뒤에도 TTL 동안 그 결과로 답한다.
        if cache and not failures and not state.query_planning_failed:
            cache.set(cache_key, state.retrieved_documents)
        return state

    return node


def grade_evidence_node(
    grade_evidence: GradeEvidence | None,
    settings: Settings,
) -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        if state.evidence.reason and not state.retrieved_documents:
            return state
        if grade_evidence is None:
            return assess_evidence(state, settings.min_similarity_score)
        with llm_stage("근거 평가"):
            state.evidence = EvidenceDecision.model_validate(
                grade_evidence(state.question, documents_from_state(state))
            )
        return state

    return node


def resolve_policy_node(
    *, final: bool, confirm_blockers: ConfirmBlockers | None = None
) -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        state.policy = resolve_policy_decision(
            state.question,
            documents_from_state(state),
            state.evidence if final else None,
            confirm_blockers,
        )
        return state

    return node


def route_policy(state: GraphState) -> RouteName:
    if state.policy.decision == "blocked":
        return "blocked"
    if state.policy.decision == "insufficient":
        return "insufficient"
    return "answerable"


def generate_policy_blocked_answer_node() -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        documents = select_evidence_documents(state)
        if not documents:
            return fallback_no_answer(state)
        return _finish(
            state, build_blocked_answer(state.policy), "blocked_by_policy", _sources_for(state, documents)
        )

    return node


def generate_answer_node(
    generate_answer: GenerateAnswer,
    generate_policy_answer: GeneratePolicyAnswer,
    use_policy_context_generation: bool,
) -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        documents = select_evidence_documents(state)
        if not documents:
            return fallback_no_answer(state)

        # 이전 대화가 있으면 질문에 컨텍스트를 주입한다 (멀티턴 지원)
        question_with_history = augment_question_with_history(state.question, state.messages)

        generate = generate_policy_answer if use_policy_context_generation else generate_answer
        with llm_stage("답변 생성"):
            answer = generate(question_with_history, documents)
        return _finish(state, answer, "answered_from_pdf", _sources_for(state, documents))

    return node


def fallback_no_answer_node() -> Callable[[GraphState], GraphState]:
    def node(state: GraphState) -> GraphState:
        return fallback_no_answer(state)

    return node


def build_chat_graph(dependencies: ChatGraphDependencies):
    graph = StateGraph(GraphState)
    graph.add_node("classify_intent", classify_intent_node(dependencies.classify_intent))
    graph.add_node("general_answer", general_answer_node())
    graph.add_node("plan_queries", plan_queries_node(dependencies.plan_search_queries))
    graph.add_node(
        "retrieve_pdf",
        retrieve_pdf_node(
            dependencies.retrieve_documents,
            dependencies.settings,
            dependencies.use_query_expansion,
            dependencies.build_cache_key,
        ),
    )
    graph.add_node(
        "resolve_policy_precheck",
        resolve_policy_node(final=False, confirm_blockers=dependencies.confirm_blockers),
    )
    graph.add_node("grade_evidence", grade_evidence_node(dependencies.grade_evidence, dependencies.settings))
    graph.add_node("resolve_policy", resolve_policy_node(final=True))
    graph.add_node("generate_blocked_answer", generate_policy_blocked_answer_node())
    graph.add_node(
        "generate_answer",
        generate_answer_node(
            dependencies.generate_answer,
            dependencies.generate_policy_answer,
            dependencies.use_policy_context_generation,
        ),
    )
    graph.add_node("fallback_no_answer", fallback_no_answer_node())

    graph.set_entry_point("classify_intent")
    graph.add_conditional_edges(
        "classify_intent",
        route_intent,
        {
            "general_answer": "general_answer",
            "rag": "resolve_rules" if dependencies.map_rules else "plan_queries",
        },
    )
    if dependencies.map_rules:
        # 판정 규칙에 걸리면 결정적 결론으로 답하고, 아니면 기존 RAG 경로로 간다.
        graph.add_node("resolve_rules", resolve_rules_node(dependencies.map_rules))
        graph.add_node("generate_rule_answer", generate_rule_answer_node())
        graph.add_conditional_edges(
            "resolve_rules", route_rules, {"rule": "generate_rule_answer", "rag": "plan_queries"}
        )
        graph.add_edge("generate_rule_answer", END)
    graph.add_edge("general_answer", END)
    graph.add_edge("plan_queries", "retrieve_pdf")
    graph.add_edge("retrieve_pdf", "resolve_policy_precheck")
    graph.add_conditional_edges(
        "resolve_policy_precheck",
        route_policy,
        {
            "blocked": "generate_blocked_answer",
            "insufficient": "grade_evidence",
            "answerable": "grade_evidence",
        },
    )
    graph.add_edge("grade_evidence", "resolve_policy")
    graph.add_conditional_edges(
        "resolve_policy",
        route_policy,
        {
            "blocked": "generate_blocked_answer",
            "insufficient": "fallback_no_answer",
            "answerable": "generate_answer",
        },
    )
    graph.add_edge("generate_blocked_answer", END)
    graph.add_edge("generate_answer", END)
    graph.add_edge("fallback_no_answer", END)
    return graph.compile()


def resolve_chat_graph_dependencies(
    classify_intent: ClassifyIntent | None = None,
    plan_search_queries: PlanSearchQueries | None = None,
    retrieve_documents: RetrieveDocuments | None = None,
    grade_evidence: GradeEvidence | None = None,
    confirm_blockers: ConfirmBlockers | None = None,
    generate_answer: GenerateAnswer | None = None,
    generate_policy_answer: GeneratePolicyAnswer | None = None,
    settings: Settings | None = None,
    map_rules: MapRules | None = None,
) -> ChatGraphDependencies:
    """주입된 단계는 그대로 쓰고, 나머지는 기본값으로 채운다."""
    settings = settings or get_settings()
    # 테스트 환경이거나 검색을 주입했으면 주입하지 않은 LLM 단계는 부르지 않는다.
    offline = settings.app_env == "test" or retrieve_documents is not None
    use_query_expansion = retrieve_documents is None or plan_search_queries is not None
    use_policy_context_generation = generate_policy_answer is not None or not offline

    if offline:
        classify_intent = classify_intent or (lambda _query: IntentDecision(intent="rag", reason="test default"))
        plan_search_queries = plan_search_queries or (lambda query: [query])
    else:
        classify_intent = classify_intent or create_intent_classifier(settings)
        plan_search_queries = plan_search_queries or (lambda query: build_search_queries(query, settings=settings))
        grade_evidence = grade_evidence or (
            lambda query, documents: grade_pdf_evidence(query, documents, settings=settings)
        )
        # 비활성 설정이면 확인 없이 키워드만으로 차단한다.
        if confirm_blockers is None and settings.blocker_check_enabled:
            confirm_blockers = create_blocker_confirmer(settings)
        if map_rules is None and settings.rules_enabled:
            map_rules = create_rule_mapper(settings)

    # 주입한 검색의 결과가 운영 캐시에 섞이지 않게, 실제 인덱스로 검색할 때만 캐시를 쓴다.
    build_cache_key = None if retrieve_documents else (lambda question: search_cache_key(question, settings))

    return ChatGraphDependencies(
        classify_intent=classify_intent,
        plan_search_queries=plan_search_queries,
        retrieve_documents=retrieve_documents
        or (lambda query: retrieve_pdf_documents_with_ensemble(query, settings)),
        grade_evidence=grade_evidence,
        confirm_blockers=confirm_blockers,
        generate_answer=generate_answer
        or (lambda query, documents: generate_pdf_answer(query, documents, settings)),
        generate_policy_answer=generate_policy_answer
        or (lambda query, documents: generate_policy_context_answer(query, documents, settings)),
        settings=settings,
        use_query_expansion=use_query_expansion,
        use_policy_context_generation=use_policy_context_generation,
        map_rules=map_rules,
        build_cache_key=build_cache_key,
    )


def _invoke_graph(
    dependencies: ChatGraphDependencies, question: str, history: list[dict[str, str]] | None
) -> GraphState:
    recent_history = list(history or [])[-4:]
    result = build_chat_graph(dependencies).invoke(GraphState(question=question, messages=recent_history))
    return GraphState.model_validate(result)


def run_chat_graph(
    question: str,
    *,
    thread_id: str | None = None,
    history: list[dict[str, str]] | None = None,
    **overrides,
) -> ChatResponse:
    """질문에 답한다. overrides는 resolve_chat_graph_dependencies의 인자다."""
    # thread_id는 요청 상관관계 식별자로만 받고 서버 상태 저장에는 사용하지 않는다.
    _ = thread_id
    state = _invoke_graph(resolve_chat_graph_dependencies(**overrides), question, history)
    return ChatResponse(
        answer=state.answer,
        sources=state.sources,
        status=state.status,
        needs_external_search=state.needs_external_search,
        intent=state.intent,
    )


def prepare_chat_stream(
    question: str,
    *,
    history: list[dict[str, str]] | None = None,
    **overrides,
) -> PreparedChatStream:
    """답변 생성 직전까지 그래프를 실행하고, 생성은 토큰 스트림으로 넘긴다.

    overrides는 resolve_chat_graph_dependencies의 인자다.
    """
    dependencies = resolve_chat_graph_dependencies(**overrides)
    settings = dependencies.settings
    pending: list[Iterator[str]] = []

    # 그래프 안에서는 답변을 만들지 않고, 생성 단계가 받은 질문·근거로 스트림만 준비한다.
    # stream_* 함수는 제너레이터라 LLM 호출은 첫 토큰을 읽을 때 시작된다.
    def defer_pdf_answer(query: str, documents: list[Document]) -> str:
        pending.append(stream_pdf_answer(query, documents, settings))
        return ""

    def defer_policy_answer(query: str, documents: list[Document]) -> str:
        pending.append(stream_policy_context_answer(query, documents, settings))
        return ""

    state = _invoke_graph(
        replace(dependencies, generate_answer=defer_pdf_answer, generate_policy_answer=defer_policy_answer),
        question,
        history,
    )
    if pending:
        chunks = pending[0]
    else:
        chunks = iter([state.answer] if state.answer else [])

    return PreparedChatStream(
        chunks=chunks,
        sources=state.sources,
        status=state.status,
        needs_external_search=state.needs_external_search,
        intent=state.intent,
    )
