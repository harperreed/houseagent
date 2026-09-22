# ABOUTME: Normalizes bounded microphone transcript snapshots into sensor observations.
# ABOUTME: Preserves historical utterance times and deduplicates overlapping bundles.

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import hashlib
import json

import structlog

from houseagent.schemas import SensorMessage


class TranscriptNormalizer:
    MAX_ENTRIES = 1000
    MAX_TEXT_CHARS = 64000
    MAX_SEEN = 20000

    def __init__(self, zone_map):
        self.zone_map = zone_map
        self._seen = OrderedDict()
        self.logger = structlog.get_logger(__name__)

    @staticmethod
    def _timestamp(raw):
        if not isinstance(raw, str):
            raise ValueError("timestamp must be a string")
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        # The transcript producer emits UTC without an offset.
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def normalize(self, bundle, received_at):
        """Return fresh snapshots containing only unseen, valid historical speech."""
        entries = bundle.get("messages")
        try:
            generated = self._timestamp(bundle.get("generated_at"))
            age = received_at - generated
            if not timedelta(0) <= age <= timedelta(minutes=5):
                raise ValueError("snapshot outside freshness window")
            if bundle.get("window") != "15min" or not isinstance(entries, list):
                raise ValueError("unsupported transcript window or entries")
        except (ValueError, TypeError, OverflowError):
            self.logger.warning(
                "transcript.bundle_rejected",
                entries=len(entries) if isinstance(entries, list) else 0,
            )
            return []

        groups = {}
        pending = set()
        rejected = max(0, len(entries) - self.MAX_ENTRIES)
        duplicates = 0
        chars = 0
        for entry in entries[: self.MAX_ENTRIES]:
            try:
                if not isinstance(entry, dict):
                    raise ValueError("entry must be an object")
                device, text = entry.get("device"), entry.get("text")
                if (
                    not isinstance(device, str)
                    or not device.strip()
                    or len(device) > 128
                ):
                    raise ValueError("invalid device")
                if (
                    not isinstance(text, str)
                    or len(text) > self.MAX_TEXT_CHARS
                    or not text.strip()
                ):
                    raise ValueError("invalid text")
                timestamp = self._timestamp(entry.get("timestamp"))
                if not timedelta(0) <= generated - timestamp <= timedelta(minutes=15):
                    raise ValueError("utterance outside historical window")
                utterance = {
                    "device": device.strip(),
                    "text": text,
                    "timestamp": timestamp.isoformat(),
                }
                digest = hashlib.sha256(
                    json.dumps(utterance, sort_keys=True).encode()
                ).digest()
                if digest in self._seen or digest in pending:
                    duplicates += 1
                    continue
                if chars + len(text) > self.MAX_TEXT_CHARS:
                    raise ValueError("transcript context limit")
                groups.setdefault(device.strip(), []).append(utterance)
                pending.add(digest)
                chars += len(text)
            except (ValueError, TypeError, OverflowError):
                rejected += 1

        # Build every sensor observation before committing deduplication state.
        messages = []
        for device, utterances in groups.items():
            zone = self.zone_map.get(device, "unknown")
            if not isinstance(zone, str) or not zone.strip() or zone.strip() == "None":
                zone = "unknown"
            messages.append(
                SensorMessage(
                    ts=generated.isoformat(),
                    sensor_id=f"microphone.{device}",
                    sensor_type="transcript",
                    zone_id=zone,
                    value={
                        "historical": True,
                        "window": "15min",
                        "device": device,
                        "utterances": utterances,
                    },
                )
            )
        for digest in pending:
            self._seen[digest] = None
        while len(self._seen) > self.MAX_SEEN:
            self._seen.popitem(last=False)
        self.logger.info(
            "transcript.normalized",
            accepted=len(pending),
            rejected=rejected,
            duplicates=duplicates,
            microphones=len(messages),
        )
        return messages
