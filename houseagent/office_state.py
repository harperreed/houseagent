# ABOUTME: Reduces normalized sensor messages into bounded evidence windows
# ABOUTME: Tracks prior values without merging evidence across office locations

from collections import OrderedDict, defaultdict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any

from houseagent.schemas import SensorMessage
from houseagent.signals import EvidenceObservation, EvidenceWindow


_IMAGE_KEYS = frozenset(
    {"image", "image_blob", "image_base64", "base64_image", "image_data"}
)

PartitionKey = tuple[str, int, str, str]
SensorKey = tuple[str, int, str, str]


def _event_time(raw: str) -> datetime:
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    # Naive legacy values represent system local wall time. SensorMessage's
    # legacy converter uses the same policy before emitting aware timestamps.
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.astimezone()
    return parsed.astimezone(timezone.utc)


def _without_images(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _without_images(item)
            for key, item in value.items()
            if key.lower() not in _IMAGE_KEYS
        }
    if isinstance(value, list):
        return [_without_images(item) for item in value]
    return value


def _evidence_id(message: SensorMessage, timestamp: datetime, value: dict) -> str:
    fact = {
        "site_id": message.site_id,
        "floor": message.floor,
        "zone_id": message.zone_id,
        "sensor_id": message.sensor_id,
        "sensor_type": message.sensor_type,
        "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
        "value": value,
    }
    encoded = json.dumps(
        fact, sort_keys=True, separators=(",", ":"), default=str
    ).encode()
    return f"ev_{hashlib.sha256(encoded).hexdigest()}"


class OfficeState:
    """Maintain recent sensor state and produce location-safe evidence windows."""

    def __init__(
        self,
        *,
        grouping_window: timedelta = timedelta(seconds=60),
        freshness: timedelta = timedelta(minutes=5),
        max_state_entries: int = 10_000,
        max_seen_entries: int = 20_000,
    ) -> None:
        if grouping_window <= timedelta(0) or freshness <= timedelta(0):
            raise ValueError("grouping_window and freshness must be positive")
        if max_state_entries < 1 or max_seen_entries < 1:
            raise ValueError("state bounds must be positive")
        self.grouping_window = grouping_window
        self.freshness = freshness
        self.max_state_entries = max_state_entries
        self.max_seen_entries = max_seen_entries
        self._state: OrderedDict[SensorKey, tuple[datetime, dict[str, Any]]] = (
            OrderedDict()
        )
        self._seen: OrderedDict[str, datetime] = OrderedDict()

    def observe(
        self, messages: list[SensorMessage], now: datetime
    ) -> list[EvidenceWindow]:
        """Reduce and commit a batch for callers without delivery transactions."""
        committed = []
        for window in self.prepare(messages, now):
            staged = self.stage(window)
            if staged is not None:
                self.commit(staged)
                committed.append(staged)
        return committed

    def prepare(
        self, messages: list[SensorMessage], now: datetime
    ) -> list[EvidenceWindow]:
        """Build candidate windows without changing committed sensor state."""
        now = self._normalize_now(now)
        self._prune(now)
        working_state = deepcopy(self._state)
        working_seen = set(self._seen)
        candidates: list[tuple[SensorMessage, datetime, dict[str, Any], str]] = []
        cutoff = now - self.freshness
        for message in messages:
            try:
                timestamp = _event_time(message.ts)
            except (TypeError, ValueError):
                continue
            if timestamp < cutoff or timestamp > now:
                continue
            value = _without_images(deepcopy(message.value))
            evidence_id = _evidence_id(message, timestamp, value)
            candidates.append((message, timestamp, value, evidence_id))

        candidates.sort(
            key=lambda item: (
                item[0].site_id,
                item[0].floor,
                item[0].zone_id,
                item[1],
                item[0].sensor_id,
                item[3],
            )
        )
        by_location: dict[PartitionKey, list[EvidenceObservation]] = defaultdict(list)
        for message, timestamp, value, evidence_id in candidates:
            if evidence_id in working_seen:
                continue
            sensor_key = (
                message.site_id,
                message.floor,
                message.zone_id,
                message.sensor_id,
            )
            previous = working_state.get(sensor_key)
            if previous is not None and timestamp <= previous[0]:
                continue
            observation = EvidenceObservation(
                id=evidence_id,
                sensor_id=message.sensor_id,
                sensor_type=message.sensor_type,
                timestamp=timestamp,
                value=value,
                previous_value=deepcopy(previous[1]) if previous else None,
            )
            location = (
                message.site_id,
                message.floor,
                message.zone_id,
                message.sensor_id if message.zone_id.lower() == "unknown" else "",
            )
            by_location[location].append(observation)
            working_state[sensor_key] = (timestamp, deepcopy(value))
            working_state.move_to_end(sensor_key)
            working_seen.add(evidence_id)

        windows: list[EvidenceWindow] = []
        for location in sorted(by_location):
            observations = by_location[location]
            start = 0
            while start < len(observations):
                anchor = observations[start].timestamp
                end = start + 1
                while (
                    end < len(observations)
                    and observations[end].timestamp - anchor <= self.grouping_window
                ):
                    end += 1
                group = observations[start:end]
                windows.append(
                    EvidenceWindow(
                        site_id=location[0],
                        floor=location[1],
                        zone_id=location[2],
                        observed_at=group[-1].timestamp,
                        observations=group,
                    )
                )
                start = end
        return windows

    def stage(self, window: EvidenceWindow) -> EvidenceWindow | None:
        """Rebase a prepared window on state confirmed by prior publications."""
        working_state = deepcopy(self._state)
        observations: list[EvidenceObservation] = []
        for observation in window.observations:
            if observation.id in self._seen:
                continue
            sensor_key = (
                window.site_id,
                window.floor,
                window.zone_id,
                observation.sensor_id,
            )
            previous = working_state.get(sensor_key)
            if previous is not None and observation.timestamp <= previous[0]:
                continue
            staged = observation.model_copy(
                update={"previous_value": deepcopy(previous[1]) if previous else None}
            )
            observations.append(staged)
            working_state[sensor_key] = (
                observation.timestamp,
                deepcopy(observation.value),
            )
        if not observations:
            return None
        return window.model_copy(
            update={
                "observed_at": observations[-1].timestamp,
                "observations": observations,
            }
        )

    def commit(self, window: EvidenceWindow) -> None:
        """Record a window only after its observation signal is acknowledged."""
        for observation in window.observations:
            sensor_key = (
                window.site_id,
                window.floor,
                window.zone_id,
                observation.sensor_id,
            )
            self._state[sensor_key] = (
                observation.timestamp,
                deepcopy(observation.value),
            )
            self._state.move_to_end(sensor_key)
            self._seen[observation.id] = observation.timestamp
            self._seen.move_to_end(observation.id)
            self._enforce_bounds()

    @staticmethod
    def _normalize_now(now: datetime) -> datetime:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return now.astimezone(timezone.utc)

    def _prune(self, now: datetime) -> None:
        cutoff = now - self.freshness
        for key, (timestamp, _) in list(self._state.items()):
            if timestamp < cutoff:
                del self._state[key]
        for evidence_id, timestamp in list(self._seen.items()):
            if timestamp < cutoff:
                del self._seen[evidence_id]

    def _enforce_bounds(self) -> None:
        while len(self._state) > self.max_state_entries:
            self._state.popitem(last=False)
        while len(self._seen) > self.max_seen_entries:
            self._seen.popitem(last=False)
