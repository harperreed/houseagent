# ABOUTME: Verifies the optional narrative writer stays lazy and evidence-bound
# ABOUTME: Guards model, timeout, retry, and prompt behavior at the provider edge

from types import SimpleNamespace

from houseagent.house_bot import HouseBot


class Completions:
    def __init__(self):
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content="Door opened. 🎉"))
            ]
        )


def test_writer_uses_one_model_and_grounded_evidence_prompt(monkeypatch):
    completions = Completions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    monkeypatch.setenv("NARRATIVE_MODEL", "writer-test")
    bot = HouseBot(client=client)

    result = bot.generate_response(
        {"site_id": "hq", "observations": [{"sensor_id": "door-1"}]},
        ["A prior line."],
    )

    assert result == "Door opened."
    request = completions.calls[0]
    assert request["model"] == "writer-test"
    assert request["reasoning_effort"] == "low"
    assert request["max_completion_tokens"] == 1024
    assert len(request["messages"]) == 2
    assert "door-1" in request["messages"][1]["content"]
    assert "A prior line." in request["messages"][1]["content"]
    assert "tool" not in str(request).lower()


def test_openai_client_is_created_lazily_with_bounded_transport(monkeypatch):
    created = []
    completions = Completions()

    def factory(**kwargs):
        created.append(kwargs)
        return SimpleNamespace(chat=SimpleNamespace(completions=completions))

    monkeypatch.setattr("houseagent.house_bot.OpenAI", factory)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    bot = HouseBot()
    assert created == []

    bot.generate_response({"observations": []}, [])

    assert created == [{"api_key": None, "timeout": 20.0, "max_retries": 0}]


def test_writer_has_no_openai_judgment_method():
    assert not hasattr(HouseBot, "should_respond")
