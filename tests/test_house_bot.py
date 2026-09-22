# ABOUTME: Tests the narrative writer's small public surface and provider request
# ABOUTME: Ensures drafting stays fixed-model, evidence-bound, and emoji-free

from types import SimpleNamespace

from houseagent.house_bot import HouseBot


class Client:
    def __init__(self, content="A measured fact. 🌡️"):
        self.content = content
        self.requests = []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **request):
        self.requests.append(request)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))]
        )


def test_generate_response_uses_evidence_and_fixed_narrative_model(monkeypatch):
    monkeypatch.setenv("NARRATIVE_MODEL", "terra-test")
    client = Client()
    bot = HouseBot(client=client)

    response = bot.generate_response({"sensor_id": "temperature-1"}, [])

    assert response == "A measured fact."
    assert client.requests[0]["model"] == "terra-test"
    assert "temperature-1" in client.requests[0]["messages"][1]["content"]


def test_strip_emojis_preserves_plain_text():
    assert HouseBot.strip_emojis("Hello 👋 World") == "Hello  World"


def test_transcript_draft_preserves_speech_as_unverified_evidence():
    client = Client(content="The projector came up in conversation.")
    bot = HouseBot(client=client)
    bot.generate_response(
        {
            "sensor_type": "transcript",
            "utterances": [{"text": "The projector is flickering."}],
        },
        [],
    )
    prompt = client.requests[0]["messages"][0]["content"]
    assert "not speaker identities" in prompt
    assert "not independently verified" in prompt
    assert "utterance timestamps" in prompt
