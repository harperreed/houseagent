# ABOUTME: Adapts office evidence to bounded Jev assessment and review calls
# ABOUTME: Turns SDK, transport, and answer failures into a stable typed error

from collections.abc import Sequence
import math
from typing import Any, Literal, cast

from pydantic import ValidationError
from typesafe_sdk import (
    Choice,
    ChoiceAnswer,
    Noul,
    NoulAnswer,
    RetryPolicy,
    TypeSafeClient,
    TypeSafeError,
)

from houseagent.signals import EvidenceWindow, Judgment, OfficeSignal


Category = Literal["activity", "environment", "equipment", "unknown"]
Significance = Literal["routine", "notable", "urgent"]

_CATEGORIES = {"activity", "environment", "equipment", "unknown"}
_SIGNIFICANCE = {"routine", "notable", "urgent"}
_ASSESSMENT_CONFIDENCE_THRESHOLD = 0.5
_NARRATE_THRESHOLD = 0.8
_REVIEW_THRESHOLD = 0.8
_REPETITION_LIMIT = 0.2


class JudgmentError(RuntimeError):
    """A stable application error for unavailable or invalid Jev judgment."""


class JevJudge:
    """Ask Jev bounded questions about evidence and draft narrative."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float = 8.0,
        max_retries: int = 1,
        history_limit: int = 20,
    ) -> None:
        if history_limit < 1:
            raise ValueError("history_limit must be positive")
        self._api_key = api_key
        self._model = model
        self._base_url = base_url
        self._timeout = timeout
        self._history_limit = history_limit
        self._retry = RetryPolicy(
            max_retries=max_retries,
            backoff_initial=0.1,
            backoff_max=0.5,
            timeout=max(timeout * (max_retries + 1) + 0.5, timeout),
        )

    def assess(
        self,
        window: EvidenceWindow,
        recent_signals: Sequence[OfficeSignal | dict[str, Any]],
    ) -> Judgment:
        """Classify one evidence window without inventing missing facts."""
        state = {
            "evidence": window.model_dump(mode="json"),
            "recent_signals": [
                self._json_value(item)
                for item in recent_signals[-self._history_limit :]
            ],
        }
        response = self._system_one(
            state,
            {
                "category": Choice(
                    instructions=(
                        "Classify only what the supplied sensor evidence supports. "
                        "A null previous_value is an unknown initial state, not an "
                        "arrival or change. Use unknown when the evidence is "
                        "insufficient or ambiguous."
                    ),
                    criteria={
                        "activity": "Occupancy or movement activity.",
                        "environment": "Measured ambient conditions.",
                        "equipment": "Device or building equipment state.",
                        "unknown": "Insufficient or ambiguous evidence.",
                    },
                ),
                "significance": Choice(
                    instructions="Rate the operational significance of this evidence.",
                    criteria={
                        "routine": "Expected and low consequence.",
                        "notable": "Useful to notice, without immediate danger.",
                        "urgent": "Needs prompt attention.",
                    },
                ),
                "narrate": Noul(
                    instructions=(
                        "Is this evidence useful enough to narrate now, considering "
                        "the recent structured signals?"
                    )
                ),
            },
        )
        category_answer = self._answer(response.answers, "category", ChoiceAnswer)
        significance_answer = self._answer(
            response.answers, "significance", ChoiceAnswer
        )
        narrate_answer = self._answer(response.answers, "narrate", NoulAnswer)
        self._validate_model(response.model)
        self._validate_choice(category_answer, "category")
        self._validate_choice(significance_answer, "significance")
        self._validate_noul(narrate_answer, "narrate")
        if category_answer.choice not in _CATEGORIES:
            raise JudgmentError("Jev returned an invalid category answer")
        if significance_answer.choice not in _SIGNIFICANCE:
            raise JudgmentError("Jev returned an invalid significance answer")
        confidence = min(category_answer.confidence, significance_answer.confidence)
        category_uncertain = (
            category_answer.confidence <= _ASSESSMENT_CONFIDENCE_THRESHOLD
        )
        category: Category = cast(
            Category, "unknown" if category_uncertain else category_answer.choice
        )
        narrate = (
            confidence > _ASSESSMENT_CONFIDENCE_THRESHOLD
            and category != "unknown"
            and narrate_answer.noul >= _NARRATE_THRESHOLD
        )
        try:
            return Judgment(
                category=category,
                significance=cast(Significance, significance_answer.choice),
                narrate=narrate,
                confidence=confidence,
                model=response.model,
            )
        except ValidationError as error:
            raise JudgmentError("Jev returned invalid assessment data") from error

    def review(
        self,
        window: EvidenceWindow,
        text: str,
        recent_narratives: Sequence[str],
    ) -> bool:
        """Accept a draft only when all independent review gates pass."""
        response = self._system_one(
            {
                "evidence": window.model_dump(mode="json"),
                "draft": text,
                "recent_narratives": list(recent_narratives[-self._history_limit :]),
            },
            {
                "grounding": Noul(
                    instructions=(
                        "Is every factual claim in the draft supported by the "
                        "supplied evidence?"
                    )
                ),
                "repetition": Noul(
                    instructions=(
                        "Does the draft repeat the substance or joke of a recent "
                        "narrative?"
                    )
                ),
                "worth_saying": Noul(
                    instructions=(
                        "Is this draft worth saying aloud as a brief office "
                        "observation? A specific useful fact is sufficient; "
                        "fresh dry humor is welcome but optional. Reject generic "
                        "insults, forced jokes, and empty commentary. "
                        "Absurd comparison is style, not a factual claim."
                    )
                ),
            },
        )
        grounding = self._answer(response.answers, "grounding", NoulAnswer)
        repetition = self._answer(response.answers, "repetition", NoulAnswer)
        worth_saying = self._answer(response.answers, "worth_saying", NoulAnswer)
        self._validate_model(response.model)
        self._validate_noul(grounding, "grounding")
        self._validate_noul(repetition, "repetition")
        self._validate_noul(worth_saying, "worth_saying")
        return (
            grounding.noul >= _REVIEW_THRESHOLD
            and repetition.noul <= _REPETITION_LIMIT
            and worth_saying.noul >= _REVIEW_THRESHOLD
        )

    def _system_one(self, state: dict[str, Any], questions: dict[str, Any]):
        try:
            with TypeSafeClient(
                api_key=self._api_key,
                model=self._model,
                base_url=self._base_url,
                timeout=self._timeout,
                retry=self._retry,
            ) as client:
                return client.system_one(state=state, questions=questions)
        except TypeSafeError as error:
            message = str(error)
            if "No API key" in message:
                raise JudgmentError(
                    "Jev configuration is missing an API key"
                ) from error
            raise JudgmentError("Jev request failed") from error
        except Exception as error:
            raise JudgmentError("Jev returned a malformed response") from error

    @staticmethod
    def _answer(answers: dict[str, Any], name: str, answer_type: type):
        answer = answers.get(name)
        if not isinstance(answer, answer_type):
            raise JudgmentError(f"Jev response is missing a valid {name} answer")
        return answer

    @staticmethod
    def _validate_model(model: str) -> None:
        if not isinstance(model, str) or not model.strip():
            raise JudgmentError("Jev returned an invalid model")

    @classmethod
    def _validate_choice(cls, answer: ChoiceAnswer, name: str) -> None:
        cls._validate_probability(answer.confidence, f"{name} confidence")
        if not answer.probabilities:
            raise JudgmentError(f"Jev returned empty {name} probabilities")
        for label, probability in answer.probabilities.items():
            cls._validate_probability(probability, f"{name} probability for {label}")

    @classmethod
    def _validate_noul(cls, answer: NoulAnswer, name: str) -> None:
        cls._validate_probability(answer.noul, name)

    @staticmethod
    def _validate_probability(value: float, name: str) -> None:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise JudgmentError(f"Jev returned a non-numeric {name}")
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise JudgmentError(f"Jev returned an out-of-range {name}")

    @staticmethod
    def _json_value(item: OfficeSignal | dict[str, Any]) -> dict[str, Any]:
        return item.model_dump(mode="json") if isinstance(item, OfficeSignal) else item
