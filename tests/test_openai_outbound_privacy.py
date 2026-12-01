from types import SimpleNamespace

from app.services import answer_providers, rag_service


PRIVATE_QUESTION = "제 이름은 김민수입니다. 연락처는 010-1234-5678이고 진단명은 급성 위염입니다."


def test_generate_redacts_user_content_before_provider_call(monkeypatch):
    captured = {}
    provider = SimpleNamespace(vendor="openai", name="openai-41")

    monkeypatch.setattr(answer_providers, "resolve", lambda _name=None: provider)
    monkeypatch.setitem(
        answer_providers._DISPATCH,
        "openai",
        lambda _provider, system, user: captured.update(system=system, user=user) or "ok",
    )

    answer, _ = answer_providers.generate("system", PRIVATE_QUESTION, "openai-41")

    assert answer == "ok"
    assert "김민수" not in captured["user"]
    assert "010-1234-5678" not in captured["user"]
    assert "급성 위염" not in captured["user"]


def test_generate_json_redacts_user_content_before_provider_call(monkeypatch):
    captured = {}
    provider = SimpleNamespace(vendor="openai", name="openai-41")

    monkeypatch.setattr(answer_providers, "resolve", lambda _name=None: provider)
    monkeypatch.setitem(
        answer_providers._JSON_DISPATCH,
        "openai",
        lambda _provider, system, user: captured.update(system=system, user=user) or "{}",
    )

    result, _ = answer_providers.generate_json("system", PRIVATE_QUESTION, "openai-41")

    assert result == "{}"
    assert "김민수" not in captured["user"]
    assert "010-1234-5678" not in captured["user"]
    assert "급성 위염" not in captured["user"]


def test_direct_rag_openai_compatibility_path_redacts_user_content(monkeypatch):
    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)
            choice = SimpleNamespace(message=SimpleNamespace(content="ok"))
            return SimpleNamespace(choices=[choice])

    client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))

    result = rag_service._call_llm(PRIVATE_QUESTION, client=client)

    user_content = captured["messages"][1]["content"]
    assert result == "ok"
    assert "김민수" not in user_content
    assert "010-1234-5678" not in user_content
    assert "급성 위염" not in user_content
