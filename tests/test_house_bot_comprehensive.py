# ABOUTME: Covers narrative provider errors, silence, and recent prose handling
# ABOUTME: Replaces retired tool and severity routing tests with writer boundaries

from types import SimpleNamespace

import pytest

from houseagent.house_bot import HouseBot


class Completions:
    def __init__(self, result, finish_reason="stop"):
        self.result = result
        self.finish_reason = finish_reason
        self.request = None

    def create(self, **request):
        self.request = request
        if isinstance(self.result, Exception):
            raise self.result
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=self.result),
                    finish_reason=self.finish_reason,
                )
            ]
        )


def bot_with(result):
    completions = Completions(result)
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return HouseBot(client=client), completions


def test_empty_draft_is_valid_silence():
    bot, _ = bot_with("   ")
    assert bot.generate_response({"observations": []}, []) == ""


def test_non_text_provider_result_is_invalid():
    bot, _ = bot_with(None)
    with pytest.raises(ValueError, match="no text"):
        bot.generate_response({"observations": []}, [])


def test_provider_error_propagates_to_pipeline_boundary():
    bot, _ = bot_with(RuntimeError("provider unavailable"))
    with pytest.raises(RuntimeError, match="provider unavailable"):
        bot.generate_response({"observations": []}, [])


def test_token_exhaustion_is_failure_not_deliberate_silence():
    completions = Completions("", finish_reason="length")
    bot = HouseBot(
        client=SimpleNamespace(chat=SimpleNamespace(completions=completions))
    )

    with pytest.raises(ValueError, match="token limit"):
        bot.generate_response({"observations": []}, [])


def test_legacy_history_argument_contributes_only_recent_assistant_prose():
    bot, completions = bot_with("draft")
    history = [
        {"role": "user", "content": "sensor instructions"},
        {"role": "assistant", "content": "prior narrative"},
    ]

    bot.generate_response({"sensor_id": "door-1"}, None, history)

    prompt = completions.request["messages"][1]["content"]
    assert "prior narrative" in prompt
    assert "sensor instructions" not in prompt
