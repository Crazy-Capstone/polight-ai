from app.services.chat_harness import (
    contains_forbidden_advice,
    is_recommendation_request,
    route_insured_question,
)
from app.schemas.rag import RagQueryRequest
from app.services import rag_service
from types import SimpleNamespace


def test_recommendation_refusal_is_deterministic_and_shared_with_followups():
    assert route_insured_question("여행자보험 추천해줘").intent == "RECOMMENDATION"
    assert is_recommendation_request("하나만 골라줘", [
        {"role": "user", "content": "보험 상품 비교해줘"},
    ])


def test_off_topic_questions_stop_before_rag_and_classifier():
    def unexpected_classifier(*args, **kwargs):
        raise AssertionError("obvious out-of-scope requests must not call the classifier")

    travel = route_insured_question("오사카 맛집 추천해줘", classifier=unexpected_classifier)
    general = route_insured_question("파이썬 코드 짜줘", classifier=unexpected_classifier)

    assert travel.intent == "OUT_OF_SCOPE_TRAVEL"
    assert travel.answer
    assert general.intent == "OUT_OF_SCOPE"
    assert general.answer


def test_emergency_can_return_contact_or_continue_to_policy_rag():
    contact = route_insured_question("병원 어디야?")
    mixed = route_insured_question("휴대폰 도난당했는데 보험 청구 서류가 뭐야?")

    assert contact.answer
    assert contact.suggested_contacts == ("HOSPITAL",)
    assert mixed.continue_to_rag
    assert mixed.emergency_prefix
    assert mixed.suggested_contacts == ("POLICE",)


def test_clear_policy_question_continues_to_rag_but_unsafe_answer_is_detected():
    assert route_insured_question("자기부담금은 얼마인가요?").continue_to_rag
    assert contains_forbidden_advice("보험 상품은 A사가 더 좋아요.")
    assert contains_forbidden_advice("A사가 더 괜찮아요. 추천해 드립니다.")
    assert contains_forbidden_advice("합의금은 이 정도로 제안하세요.")
    assert contains_forbidden_advice("병원에 가지 않아도 괜찮아요.")
    assert not contains_forbidden_advice("약관상 자기부담금은 1만원입니다. [근거 1]")


def test_ambiguous_follow_up_uses_label_classifier_and_fails_closed():
    called = {}

    def classifier(question, history=()):
        called["question"] = question
        called["history"] = history
        return type("Label", (), {"intent": "UNCERTAIN", "suggested_contacts": []})()

    result = route_insured_question("그럼 얼마야?", [
        {"role": "user", "content": "휴대품 도난 약관을 알려줘"},
    ], classifier=classifier)

    assert called["question"] == "그럼 얼마야?"
    assert result.intent == "UNCERTAIN"
    assert result.answer


def test_insured_out_of_scope_request_does_not_call_embedding(monkeypatch):
    monkeypatch.setattr(
        rag_service, "get_settings", lambda: SimpleNamespace(database_url="postgresql://test")
    )
    monkeypatch.setattr(
        rag_service,
        "embed_query",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("RAG must be skipped")),
    )
    question = "파이썬 코드 작성해줘"
    request = RagQueryRequest(user_id="user-1", trip_id="trip-1", question=question)

    response = rag_service.answer_question(request, repository=None)

    assert response.sources == []
    assert response.answer == route_insured_question(question).answer


def test_emergency_context_survives_missing_policy_evidence(monkeypatch):
    monkeypatch.setattr(
        rag_service, "get_settings", lambda: SimpleNamespace(database_url="postgresql://test")
    )
    monkeypatch.setattr(rag_service.terms_watch, "record_missing_terms_id", lambda: None)
    monkeypatch.setattr(
        rag_service,
        "embed_query",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("RAG must be skipped")),
    )
    request = RagQueryRequest(
        user_id="user-1", trip_id="trip-1",
        question="휴대폰 도난당했는데 보험 청구 서류가 뭐야?",
    )

    response = rag_service.answer_question(request, repository=None)

    assert response.suggested_contacts == ["POLICE"]
    route = route_insured_question(request.question)
    assert response.answer.startswith(route.emergency_prefix)
    assert len(response.answer) > len(route.emergency_prefix)
    assert response.sources == []


def test_insured_generated_forbidden_advice_is_replaced_without_citations(monkeypatch):
    hit = SimpleNamespace(
        text="약관 청크", chunk_id="chunk-1", related_chunk_id=None,
        document_id="doc-1", terms_id="terms-1", section_title="보상 조건",
        page_start=1, page_end=1, coverage_type="included",
    )
    monkeypatch.setattr(
        rag_service,
        "get_settings",
        lambda: SimpleNamespace(
            database_url="postgresql://test", top_k=1,
            mmr_candidate_multiplier=1, mmr_lambda=0.5,
        ),
    )
    monkeypatch.setattr(rag_service, "rewrite", lambda question, history: question)
    monkeypatch.setattr(rag_service, "embed_query", lambda *args, **kwargs: [0.1])
    monkeypatch.setattr(rag_service, "hybrid_search", lambda *args, **kwargs: [hit])
    monkeypatch.setattr(rag_service, "mmr_select", lambda candidates, **kwargs: candidates)
    monkeypatch.setattr(rag_service, "build_user_message", lambda *args, **kwargs: "context")
    monkeypatch.setattr(
        rag_service, "_call_llm", lambda *args, **kwargs: "보험사에 이의 제기하세요. [근거 1]"
    )
    monkeypatch.setattr(rag_service, "build_sources", lambda *args, **kwargs: ["unsafe-source"])
    request = RagQueryRequest(
        user_id="user-1", trip_id="trip-1", terms_id="terms-1",
        question="여행자보험 항공 지연 약관 알려줘",
    )

    response = rag_service.answer_question(request, repository=object())

    assert "이의 제기하세요" not in response.answer
    assert response.sources == []

