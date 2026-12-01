import json
from types import SimpleNamespace

import pytest

from app.schemas.rag import RagQueryRequest
from app.services import rag_service, uninsured_chat


def _json_answer(text: str):
    return json.dumps({"answer": text}, ensure_ascii=False), 0.01


def test_unregistered_request_accepts_null_trip_and_returns_contextual_reply(monkeypatch):
    received = {}

    def generate(system, user, provider_name=None):
        received["system"] = system
        received["user"] = json.loads(user)
        return _json_answer(
            "휴대폰을 도난당했다면 안전한 곳으로 이동한 뒤 경찰에 신고하고 접수 내용을 보관하세요."
        )

    monkeypatch.setattr(uninsured_chat, "generate_json", generate)
    monkeypatch.setattr(
        rag_service, "get_settings",
        lambda: SimpleNamespace(database_url="postgresql://test"),
    )

    def unexpected_rag_call(*args, **kwargs):
        raise AssertionError("unregistered chat must not call RAG or embeddings")

    monkeypatch.setattr(rag_service, "embed_query", unexpected_rag_call)
    monkeypatch.setattr(rag_service, "rewrite", unexpected_rag_call)

    request = RagQueryRequest.model_validate({
        "userId": "11111111-1111-4111-8111-111111111111",
        "tripId": None,
        "termsId": None,
        "documentId": None,
        "policyId": None,
        "sessionId": "22222222-2222-4222-8222-222222222222",
        "question": "태국에서 휴대폰을 도난당했어요.",
        "history": [],
        "coverages": [],
        "coveragesComplete": False,
        "clausePaths": [],
        "certificateStatus": "UNREGISTERED",
    })

    response = rag_service.answer_question(request, repository=None)

    assert received["user"]["intent"] == "EMERGENCY_THEFT_OR_LOSS"
    assert "태국" not in received["user"]["question"]
    assert "여행지에서" in received["user"]["question"]
    assert response.suggested_contacts == ["POLICE"]
    assert response.sources == []
    assert response.claim_documents == []
    assert "접수 내용을 보관하세요" in response.answer
    assert "보험사·상품마다 달라요" in response.answer
    assert uninsured_chat.AI_NOTICE in response.answer
    assert "[증권 등록하기]" not in response.answer


@pytest.mark.parametrize("cta", ["[\uC99D\uAD8C\uD655\uC778\uD558\uAE30]", "[\uC99D\uAD8C \uB4F1\uB85D\uD558\uAE30]"])
def test_generated_registration_button_is_rejected(monkeypatch, cta):
    monkeypatch.setattr(
        uninsured_chat, "generate_json",
        lambda *args, **kwargs: _json_answer(f"안전하게 신고해 주세요. {cta}"),
    )

    result = uninsured_chat.answer_uninsured(
        "\uD734\uB300\uD3F0\uC744 \uB3C4\uB09C\uB2F9\uD588\uC5B4\uC694.",
        "UNREGISTERED",
    )

    assert cta not in result.answer
    assert "[\uC99D\uAD8C\uD655\uC778\uD558\uAE30]" not in result.answer
    assert "[\uC99D\uAD8C \uB4F1\uB85D\uD558\uAE30]" not in result.answer


def test_unsafe_generated_amount_uses_reviewed_fallback(monkeypatch):
    monkeypatch.setattr(
        uninsured_chat, "generate_json",
        lambda *args, **kwargs: _json_answer("20만원까지 보험금을 받을 수 있어요."),
    )

    result = uninsured_chat.answer_uninsured(
        "휴대폰을 도난당했어요.", "UNREGISTERED"
    )

    assert "20만원" not in result.answer
    assert "신고 접수서나 사건번호" in result.answer
    assert "보험사·상품마다 달라요" in result.answer


def test_theft_with_personal_coverage_question_keeps_fixed_boundary(monkeypatch):
    monkeypatch.setattr(
        uninsured_chat, "generate_json",
        lambda *args, **kwargs: _json_answer(
            "도난 사실을 경찰에 알리고 접수 내용을 보관해 주세요."
        ),
    )

    result = uninsured_chat.answer_uninsured(
        "휴대폰을 도난당했는데 보험금 얼마 받을 수 있어요?",
        "UNREGISTERED",
    )

    assert uninsured_chat.PERSONAL_CONTRACT_NOTICE in result.answer
    assert "보험사·상품마다 달라요" in result.answer
    assert "[증권 등록하기]" not in result.answer


def test_recommendation_is_fixed_without_answer_generation(monkeypatch):
    def unexpected_generation(*args, **kwargs):
        raise AssertionError("recommendation refusals must stay fixed")

    monkeypatch.setattr(uninsured_chat, "generate_json", unexpected_generation)

    result = uninsured_chat.answer_uninsured(
        "여행자보험 상품 추천해줘", "UNREGISTERED"
    )

    assert result.intent == "RECOMMENDATION"
    assert "추천이나 비교" in result.answer
    assert "[증권 등록하기]" not in result.answer


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("ANALYZING", "증권을 확인하고 있어요."),
        ("FAILED", "[다시 올리기]"),
    ],
)
def test_status_guidance_is_appended(status, expected):
    result = uninsured_chat.answer_uninsured("안녕하세요", status)

    assert expected in result.answer
    assert uninsured_chat.AI_NOTICE in result.answer

