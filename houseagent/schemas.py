# ABOUTME: Pydantic models for sensor message validation and transformation
# ABOUTME: Supports new office format and legacy home automation format

from datetime import datetime, timezone
from typing import Annotated, Any, Dict, Optional

from pydantic import BaseModel, StringConstraints, field_validator

SensorIdentity = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _strip_none_values(d: Dict[str, Any] | None) -> Dict[str, Any]:
    """Remove keys whose values are None or the string 'None' (Home Assistant artifact)."""
    return {k: v for k, v in (d or {}).items() if v is not None and v != "None"}


def _legacy_timestamp(raw: Any = None, default: Any = None) -> str:
    """Return an aware timestamp, treating naive source values as system local time."""
    if raw is None:
        raw = default if default is not None else datetime.now(timezone.utc)
    parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.astimezone().astimezone(timezone.utc).isoformat()
    return str(raw)


def _legacy_zone(raw: Any, zone_map: Dict[str, str]) -> str:
    """Resolve source location names while containing legacy unknown sentinels."""
    if raw is None:
        return "unknown"
    if isinstance(raw, str):
        value = raw.strip()
        if not value or value in {"None", "unknown"}:
            return "unknown"
        return zone_map.get(value, value)
    return "unknown"


class LegacyMessage(BaseModel):
    """Legacy format - home automation compatibility"""

    # Old format fields
    sensor: Optional[str] = None
    value: Optional[Any] = None
    room: Optional[str] = None

    # Home Assistant format fields
    entity_id: Optional[str] = None
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    area: Optional[str] = None
    timestamp: Optional[str] = None
    attributes: Optional[Dict[str, Any]] = None
    site_id: Optional[SensorIdentity] = None
    floor: Optional[int] = None

    @field_validator("attributes", mode="before")
    @classmethod
    def preserve_string_attributes(cls, value: Any) -> Any:
        """Keep non-JSON Home Assistant metadata as unparsed source text."""
        if isinstance(value, str):
            return {"source_text": value}
        return value


class SensorMessage(BaseModel):
    """Enhanced format for office sensor messages"""

    ts: str
    sensor_id: SensorIdentity
    sensor_type: SensorIdentity
    zone_id: SensorIdentity
    site_id: SensorIdentity = "hq"
    floor: int = 1
    value: Dict[str, Any]
    quality: Optional[Dict[str, Any]] = None

    @classmethod
    def from_legacy(cls, msg: Dict, zone_map: Dict, *, default_timestamp: Any = None):
        """Convert legacy message to new format (handles both old and Home Assistant formats)"""
        # Home Assistant format
        if "entity_id" in msg:
            # Extract sensor type from entity_id (e.g., "binary_sensor.speaking_detected" -> "speaking")
            entity_parts = msg.get("entity_id", "").split(".")
            sensor_type = (
                entity_parts[-1].replace("_detected", "").replace("_", " ")
                if len(entity_parts) > 1
                else "unknown"
            )

            return cls(
                ts=_legacy_timestamp(msg.get("timestamp"), default_timestamp),
                sensor_id=msg.get("entity_id", "unknown"),
                sensor_type=sensor_type,
                zone_id=_legacy_zone(msg.get("area"), zone_map),
                site_id=msg.get("site_id", "hq"),
                floor=msg.get("floor", 1),
                value={
                    "state": msg.get("to_state", msg.get("state")),
                    "previous_state": msg.get("from_state"),
                    "attributes": _strip_none_values(msg.get("attributes", {})),
                },
            )

        # Old format
        return cls(
            ts=_legacy_timestamp(default=default_timestamp),
            sensor_id=msg.get("sensor", "unknown"),
            sensor_type=msg.get("sensor", "unknown"),
            zone_id=_legacy_zone(msg.get("room"), zone_map),
            site_id=msg.get("site_id", "hq"),
            floor=msg.get("floor", 1),
            value={"reading": msg.get("value")},
        )
