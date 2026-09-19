# ABOUTME: Turns MQTT sensor batches into evidence-first office signal sequences
# ABOUTME: Uses Jev for judgment and publishes optional reviewed narrative last

from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
import json
import os
from typing import Any, cast
from uuid import uuid4

from pydantic import ValidationError
import structlog

from houseagent.floor_plan import FloorPlanModel
from houseagent.handlers.camera_request_handler import CameraRequestHandler
from houseagent.house_bot import HouseBot
from houseagent.judgment import JevJudge
from houseagent.office_state import OfficeState
from houseagent.schemas import LegacyMessage, SensorMessage
from houseagent.signals import (
    ErrorCode,
    EvidenceWindow,
    Judgment,
    OfficeSignal,
    SignalLocation,
)


class PublishError(RuntimeError):
    """A stable internal error for MQTT rejection or missing acknowledgment."""


class AgentListener:
    """Process accepted MQTT payloads synchronously outside the network callback."""

    def __init__(
        self,
        client: Any,
        *,
        house_bot: Any | None = None,
        judge: Any | None = None,
        office_state: OfficeState | None = None,
        clock: Callable[[], datetime] | None = None,
        narrative_cooldown_seconds: int | None = None,
        floor_plan: FloorPlanModel | None = None,
        camera_inspect_cooldown_seconds: int | None = None,
        publish_ack_timeout: float = 5.0,
    ) -> None:
        grouping_seconds = self._positive_env("SITUATION_WINDOW_SECONDS", 60)
        freshness_seconds = self._positive_env("OBSERVATION_FRESHNESS_SECONDS", 300)
        cooldown_seconds = (
            self._positive_env("NARRATIVE_COOLDOWN_SECONDS", 1200)
            if narrative_cooldown_seconds is None
            else narrative_cooldown_seconds
        )
        if cooldown_seconds < 1:
            raise ValueError("NARRATIVE_COOLDOWN_SECONDS must be positive")
        camera_cooldown_seconds = (
            self._positive_env("CAMERA_INSPECT_COOLDOWN_SECONDS", 300)
            if camera_inspect_cooldown_seconds is None
            else camera_inspect_cooldown_seconds
        )
        if camera_cooldown_seconds < 1:
            raise ValueError("CAMERA_INSPECT_COOLDOWN_SECONDS must be positive")
        if publish_ack_timeout <= 0:
            raise ValueError("publish_ack_timeout must be positive")

        self.logger = structlog.get_logger(__name__)
        self.stopped = False
        self.client = client
        self.house_bot = house_bot if house_bot is not None else HouseBot()
        self.judge = judge if judge is not None else JevJudge()
        self.office_state = office_state or OfficeState(
            grouping_window=timedelta(seconds=grouping_seconds),
            freshness=timedelta(seconds=freshness_seconds),
        )
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.narrative_cooldown = timedelta(seconds=cooldown_seconds)
        self.publish_ack_timeout = publish_ack_timeout
        self.signal_topic = os.getenv("SIGNAL_TOPIC", "houseevents/office/signals")
        self.notification_topic = os.getenv(
            "NOTIFICATION_TOPIC", "your/input/topic/here"
        )
        self.zone_map = self._zone_map_from_env()
        self.floor_plan = floor_plan or FloorPlanModel.load(
            os.getenv("FLOOR_PLAN_PATH", "config/floor_plan.json")
        )
        self.camera_request_topic = CameraRequestHandler.CAMERA_REQUEST_TOPIC
        self.camera_inspect_cooldown = timedelta(seconds=camera_cooldown_seconds)
        self.last_inspect_at: dict[tuple[str, int, str], datetime] = {}
        self.recent_signals: deque[OfficeSignal] = deque(maxlen=20)
        self.recent_narratives: deque[str] = deque(maxlen=20)
        self.last_narrative_at: datetime | None = None

    def on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        """Preserve the paho callback contract for direct and queued callers."""
        del client, userdata
        self.process_payload(msg.payload)

    def process_payload(self, payload: bytes | str) -> None:
        received_at = self._aware_now()
        raw_messages = self._decode(payload)
        if raw_messages is None:
            self._safe_operational("invalid_input")
            return

        invalid_count = 0
        messages: list[SensorMessage] = []
        for raw in raw_messages:
            try:
                messages.append(self._normalize_message(raw, received_at))
            except (AttributeError, TypeError, ValueError, ValidationError):
                invalid_count += 1

        windows = self.office_state.prepare(messages, received_at)
        for prepared in windows:
            window = self.office_state.stage(prepared)
            if window is None:
                continue
            try:
                self._process_window(window)
            except PublishError:
                self._safe_operational("publish_failed", window=window)
        for _ in range(invalid_count):
            self._safe_operational("invalid_input")

    def report_operational(self, error_code: str) -> None:
        """Publish stable worker errors without payloads or exception details."""
        if error_code not in {"queue_full", "processing_failed"}:
            error_code = "processing_failed"
        self._safe_operational(cast(ErrorCode, error_code))

    def _process_window(self, window: EvidenceWindow) -> None:
        evidence_ids = [item.id for item in window.observations]
        location = SignalLocation(
            site_id=window.site_id,
            floor=window.floor,
            zone_id=window.zone_id,
        )
        observation = OfficeSignal(
            id=self._signal_id(),
            kind="observation",
            emitted_at=self._aware_now(),
            observed_at=window.observed_at,
            location=location,
            evidence_ids=evidence_ids,
            observations=window.observations,
        )
        self._publish_signal(observation)
        self.office_state.commit(window)

        if all(
            item.previous_value is not None and item.previous_value == item.value
            for item in window.observations
        ):
            return

        try:
            judgment = self.judge.assess(window, list(self.recent_signals))
        except Exception:
            self._safe_operational("judgment_failed", window=window)
            return

        activity = OfficeSignal(
            id=self._signal_id(),
            kind="activity",
            emitted_at=self._aware_now(),
            observed_at=window.observed_at,
            location=location,
            evidence_ids=evidence_ids,
            judgment=judgment,
        )
        self._publish_signal(activity)
        self.recent_signals.append(activity)
        self._maybe_request_camera(window, judgment)
        if not judgment.narrate or self._in_cooldown(self._aware_now()):
            return

        try:
            draft = self.house_bot.generate_response(
                window.model_dump(mode="json"),
                list(self.recent_narratives),
            )
        except Exception:
            self._safe_operational("narrative_failed", window=window)
            return
        if not draft:
            return

        try:
            accepted = self.judge.review(window, draft, list(self.recent_narratives))
        except Exception:
            self._safe_operational("review_failed", window=window)
            return
        if not accepted:
            return

        narrative = OfficeSignal(
            id=self._signal_id(),
            kind="narrative",
            emitted_at=self._aware_now(),
            observed_at=window.observed_at,
            location=location,
            evidence_ids=evidence_ids,
            text=draft,
            parent_signal_id=activity.id,
        )
        self._publish_signal(narrative)
        try:
            self._publish(self.notification_topic, draft)
        except Exception:
            self._safe_operational("publish_failed", window=window)
            return
        self.last_narrative_at = self._aware_now()
        self.recent_narratives.append(draft)

    def _maybe_request_camera(self, window: EvidenceWindow, judgment: Judgment) -> None:
        """Ask the camera pipeline for a look when Jev and the gates agree."""
        if not judgment.inspect:
            return
        if any(item.sensor_id.startswith("camera.") for item in window.observations):
            return
        camera_id = self.floor_plan.camera_for_zone(window.zone_id)
        if camera_id is None:
            return
        key = (window.site_id, window.floor, window.zone_id)
        now = self._aware_now()
        last = self.last_inspect_at.get(key)
        if last is not None and now - last < self.camera_inspect_cooldown:
            return
        try:
            self._publish(
                self.camera_request_topic, json.dumps({"camera_id": camera_id})
            )
        except PublishError:
            self._safe_operational("publish_failed", window=window)
            return
        self.last_inspect_at[key] = now

    def _publish_signal(self, signal: OfficeSignal) -> None:
        self._publish(self.signal_topic, signal.model_dump_json())

    def _publish(self, topic: str, payload: str) -> None:
        try:
            result = self.client.publish(topic, payload, qos=1)
            if getattr(result, "rc", 0) != 0:
                raise PublishError("MQTT publish was not accepted")
            result.wait_for_publish(self.publish_ack_timeout)
            if not result.is_published():
                raise PublishError("MQTT publish acknowledgment timed out")
        except PublishError:
            raise
        except Exception as error:
            raise PublishError("MQTT publish failed") from error

    def _safe_operational(
        self,
        error_code: ErrorCode,
        *,
        window: EvidenceWindow | None = None,
    ) -> None:
        try:
            self._publish_operational(error_code, window=window)
        except PublishError:
            self.logger.warning(
                "operational_signal.publish_failed", error_code=error_code
            )

    def _publish_operational(
        self,
        error_code: ErrorCode,
        *,
        window: EvidenceWindow | None = None,
    ) -> None:
        now = self._aware_now()
        location = SignalLocation(
            site_id=window.site_id if window else "unknown",
            floor=window.floor if window else 0,
            zone_id=window.zone_id if window else "unknown",
        )
        signal = OfficeSignal(
            id=self._signal_id(),
            kind="operational",
            emitted_at=now,
            observed_at=window.observed_at if window else now,
            location=location,
            evidence_ids=([item.id for item in window.observations] if window else []),
            error_code=error_code,
        )
        self._publish_signal(signal)

    def _normalize_message(self, raw: Any, received_at: datetime) -> SensorMessage:
        if not isinstance(raw, dict):
            raise TypeError("sensor message must be an object")
        required = {"ts", "sensor_id", "sensor_type", "zone_id", "value"}
        if required.issubset(raw):
            return SensorMessage.model_validate(raw)
        if "sensor" in raw or "entity_id" in raw:
            legacy = LegacyMessage.model_validate(raw)
            normalized = legacy.model_dump(exclude_none=True)
            if "state" in raw:
                normalized["state"] = raw["state"]
            if "entity_id" in raw and not normalized.get("entity_id"):
                raise ValueError("legacy entity_id must be nonempty")
            return SensorMessage.from_legacy(
                normalized,
                self.zone_map,
                default_timestamp=received_at,
            )
        raise ValueError("unrecognized sensor message")

    @staticmethod
    def _zone_map_from_env() -> dict[str, str]:
        raw = os.getenv("ZONE_MAP", "{}")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ValueError("ZONE_MAP must be valid JSON") from error
        if not isinstance(value, dict) or not all(
            isinstance(key, str) and isinstance(zone, str)
            for key, zone in value.items()
        ):
            raise ValueError("ZONE_MAP must map strings to strings")
        return value

    @staticmethod
    def _decode(payload: bytes | str) -> list[Any] | None:
        try:
            decoded = json.loads(payload)
        except (TypeError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(decoded, dict):
            return None
        if "messages" in decoded:
            if not isinstance(decoded["messages"], list):
                return None
            return decoded["messages"]
        return [decoded]

    def _in_cooldown(self, now: datetime) -> bool:
        return (
            self.last_narrative_at is not None
            and now - self.last_narrative_at < self.narrative_cooldown
        )

    def _aware_now(self) -> datetime:
        now = self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _positive_env(name: str, default: int) -> int:
        raw = os.getenv(name, str(default))
        try:
            value = int(raw)
        except ValueError as error:
            raise ValueError(f"{name} must be an integer") from error
        if value < 1:
            raise ValueError(f"{name} must be positive")
        return value

    @staticmethod
    def _signal_id() -> str:
        return f"sig_{uuid4().hex}"

    def stop(self) -> None:
        self.stopped = True
