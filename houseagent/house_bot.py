# ABOUTME: Drafts optional office narrative from structured evidence and recent prose
# ABOUTME: Keeps the text model out of significance and speak-or-silence decisions

import json
import os
import re
from typing import Any

import structlog
from openai import OpenAI


class HouseBot:
    """A lazy, bounded OpenAI adapter used only to draft narrative."""

    def __init__(self, *, client: Any | None = None) -> None:
        self.logger = structlog.get_logger(__name__)
        self.system_prompt_path = os.getenv(
            "NARRATIVE_SYSTEM_PROMPT", "prompts/housebot_system.txt"
        )
        self.human_prompt_path = os.getenv(
            "NARRATIVE_HUMAN_PROMPT", "prompts/housebot_human.txt"
        )
        self.system_prompt_template: str | None = None
        self.human_prompt_template: str | None = None
        self.model = os.getenv("NARRATIVE_MODEL", "gpt-5.6-terra")
        self.client = client

    @staticmethod
    def strip_emojis(text: str) -> str:
        emoji = re.compile("[\U00010000-\U0010ffff\ufe0f]", flags=re.UNICODE)
        return emoji.sub("", text)

    def generate_response(
        self,
        current_state: Any,
        last_state: Any,
        message_history: list[dict[str, str]] | None = None,
    ) -> str:
        """Draft one line from evidence; Jev decides if it may be published."""
        self._load_prompts()
        assert self.system_prompt_template is not None
        assert self.human_prompt_template is not None
        recent_narrative = last_state
        if message_history is not None:
            recent_narrative = [
                item["content"]
                for item in message_history[-20:]
                if item.get("role") == "assistant"
                and isinstance(item.get("content"), str)
            ]
        human_prompt = self.human_prompt_template.format(
            current_state=self._json(current_state),
            last_state=self._json(recent_narrative),
        )
        response = self._client().chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": self.system_prompt_template},
                {"role": "user", "content": human_prompt},
            ],
            reasoning_effort="low",
            max_completion_tokens=1024,
        )
        choice = response.choices[0]
        if getattr(choice, "finish_reason", None) == "length":
            raise ValueError("narrative provider reached its token limit")
        content = choice.message.content
        if not isinstance(content, str):
            raise ValueError("narrative provider returned no text")
        return self.strip_emojis(content).strip()

    def _load_prompts(self) -> None:
        if self.system_prompt_template is None:
            with open(self.system_prompt_path) as prompt_file:
                self.system_prompt_template = prompt_file.read()
        if self.human_prompt_template is None:
            with open(self.human_prompt_path) as prompt_file:
                self.human_prompt_template = prompt_file.read()

    def _client(self) -> Any:
        if self.client is None:
            self.client = OpenAI(
                api_key=os.getenv("OPENAI_API_KEY"),
                timeout=20.0,
                max_retries=0,
            )
        return self.client

    @staticmethod
    def _json(value: Any) -> str:
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
