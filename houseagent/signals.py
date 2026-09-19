# ABOUTME: Defines validated evidence, judgment, and office signal envelopes
# ABOUTME: Keeps measured observations separate from inferred activity and prose

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)


ErrorCode = Literal[
    "invalid_input",
    "judgment_failed",
    "narrative_failed",
    "review_failed",
    "queue_full",
    "processing_failed",
    "publish_failed",
    "camera_failed",
]


class SignalModel(BaseModel):
    """Strict base model for data published across the signal boundary."""

    model_config = ConfigDict(extra="forbid")


class TimestampedModel(SignalModel):
    """Base model that rejects ambiguous datetimes."""

    @staticmethod
    def _aware_utc(value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return value.astimezone(timezone.utc)


class EvidenceObservation(TimestampedModel):
    """One normalized sensor fact and its prior known value, if any."""

    id: str = Field(min_length=1)
    sensor_id: str = Field(min_length=1)
    sensor_type: str = Field(min_length=1)
    timestamp: datetime
    value: dict[str, Any]
    previous_value: dict[str, Any] | None = None

    _normalize_timestamp = field_validator("timestamp")(TimestampedModel._aware_utc)

    @field_serializer("timestamp", when_used="json")
    def serialize_timestamp(self, value: datetime) -> str:
        return value.isoformat().replace("+00:00", "Z")


class EvidenceWindow(TimestampedModel):
    """Evidence from one location within a bounded event-time interval."""

    site_id: str = Field(min_length=1)
    floor: int
    zone_id: str = Field(min_length=1)
    observed_at: datetime
    observations: list[EvidenceObservation] = Field(min_length=1)

    _normalize_observed_at = field_validator("observed_at")(TimestampedModel._aware_utc)

    @field_serializer("observed_at", when_used="json")
    def serialize_observed_at(self, value: datetime) -> str:
        return value.isoformat().replace("+00:00", "Z")


class SignalLocation(SignalModel):
    """Physical partition used by office evidence and signals."""

    site_id: str = Field(min_length=1)
    floor: int
    zone_id: str = Field(min_length=1)


class Judgment(SignalModel):
    """Jev's bounded interpretation of an evidence window."""

    category: Literal["activity", "environment", "equipment", "unknown"]
    significance: Literal["routine", "notable", "urgent"]
    narrate: bool
    inspect: bool = False
    confidence: float = Field(ge=0.0, le=1.0)
    model: str = Field(min_length=1)


class OfficeSignal(TimestampedModel):
    """Validated envelope published to downstream office consumers."""

    id: str = Field(min_length=1)
    kind: Literal["observation", "activity", "narrative", "operational"]
    emitted_at: datetime
    observed_at: datetime
    location: SignalLocation
    evidence_ids: list[str]
    observations: list[EvidenceObservation] = Field(default_factory=list)
    judgment: Judgment | None = None
    text: str | None = None
    parent_signal_id: str | None = None
    error_code: ErrorCode | None = None

    _normalize_datetimes = field_validator("emitted_at", "observed_at")(
        TimestampedModel._aware_utc
    )

    @field_serializer("emitted_at", "observed_at", when_used="json")
    def serialize_datetimes(self, value: datetime) -> str:
        return value.isoformat().replace("+00:00", "Z")

    @model_validator(mode="after")
    def validate_kind_contract(self) -> "OfficeSignal":
        if self.kind == "observation":
            observation_ids = [item.id for item in self.observations]
            if not observation_ids or self.evidence_ids != observation_ids:
                raise ValueError("observation evidence_ids must match its observations")
            if self.judgment is not None or self.text is not None:
                raise ValueError("observation signals cannot contain judgment or text")
        elif self.observations:
            raise ValueError("observations are only valid on observation signals")

        if self.kind == "activity":
            if not self.evidence_ids or self.judgment is None:
                raise ValueError("activity signals require evidence and judgment")
            if self.text is not None:
                raise ValueError("activity signals cannot contain text")
        elif self.kind == "narrative":
            if (
                not self.evidence_ids
                or not self.text
                or not self.text.strip()
                or not self.parent_signal_id
                or not self.parent_signal_id.strip()
            ):
                raise ValueError(
                    "narrative signals require evidence, text, and parent_signal_id"
                )
            if self.judgment is not None:
                raise ValueError("narrative signals inherit their parent's judgment")
        elif self.kind == "operational":
            if self.error_code is None:
                raise ValueError("operational signals require an error_code")
            if self.judgment is not None or self.text is not None:
                raise ValueError("operational signals cannot contain judgment or text")

        if self.kind != "operational" and self.error_code is not None:
            raise ValueError("error_code is only valid on operational signals")
        return self
