# ABOUTME: Checks bounded historical transcript normalization and collector routing.
# ABOUTME: Exercises timestamp validation and deduplication using actual sensor messages.

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json

import pytest

from houseagent.transcripts import TranscriptNormalizer
from houseagent.message_batcher import MessageBatcher

NOW = datetime(2026, 9, 22, 20, 9, 10, tzinfo=timezone.utc)


def utterance(device="sofa", text="office conversation", seconds=30):
    return {
        "device": device,
        "text": text,
        "timestamp": (NOW - timedelta(seconds=seconds))
        .replace(tzinfo=None)
        .isoformat(),
    }


def bundle(messages=None, **changes):
    return {
        "type": "raw_transcript_bundle",
        "generated_at": NOW.replace(tzinfo=None).isoformat(),
        "window": "15min",
        "message_count": 311,
        "mics": ["sofa"],
        "messages": [utterance()] if messages is None else messages,
        **changes,
    }


def test_normalizes_real_bundle_to_one_historical_message_per_mic():
    results = TranscriptNormalizer({"sofa": "lounge"}).normalize(
        bundle([utterance(), utterance(text="another line"), utterance("unmapped")]),
        NOW,
    )
    assert len(results) == 2
    msg = results[0]
    assert (msg.sensor_id, msg.sensor_type, msg.zone_id, msg.site_id, msg.floor) == (
        "microphone.sofa",
        "transcript",
        "lounge",
        "hq",
        1,
    )
    assert msg.ts == NOW.isoformat()
    assert msg.value["historical"] is True
    assert msg.value["window"] == "15min"
    assert msg.value["device"] == "sofa"
    assert msg.value["utterances"][0] == {
        **utterance(),
        "timestamp": (NOW - timedelta(seconds=30)).isoformat(),
    }
    assert len(msg.value["utterances"]) == 2
    assert results[1].zone_id == "unknown"


def test_deduplicates_overlapping_bundles_and_normalized_timestamps():
    normalizer = TranscriptNormalizer({})
    first = utterance()
    assert (
        len(normalizer.normalize(bundle([first, first]), NOW)[0].value["utterances"])
        == 1
    )
    assert normalizer.normalize(bundle(), NOW) == []
    first["timestamp"] += "+00:00"
    results = normalizer.normalize(bundle([first, utterance(text="new")]), NOW)
    assert [u["text"] for u in results[0].value["utterances"]] == ["new"]


@pytest.mark.parametrize(
    "changes",
    [
        {"generated_at": "broken"},
        {"generated_at": (NOW - timedelta(minutes=6)).isoformat()},
        {"generated_at": (NOW + timedelta(seconds=1)).isoformat()},
        {"window": "1hour"},
        {"messages": {}},
    ],
)
def test_invalid_bundle_does_not_poison_dedup(changes):
    normalizer = TranscriptNormalizer({})
    assert normalizer.normalize(bundle(**changes), NOW) == []
    assert len(normalizer.normalize(bundle(), NOW)) == 1


def test_rejects_malformed_old_and_future_entries_but_keeps_neighbors(capsys):
    entries = [
        None,
        {},
        utterance(text=""),
        utterance(device=""),
        utterance(seconds=901),
        utterance(seconds=-1),
        {**utterance(), "timestamp": "bad"},
        utterance(),
    ]
    result = TranscriptNormalizer({}).normalize(bundle(entries), NOW)
    assert len(result[0].value["utterances"]) == 1
    logs = capsys.readouterr().out
    assert "rejected=7" in logs
    assert "office conversation" not in logs


def test_limits_entries_and_context_without_poisoning_rejected_entries():
    normalizer = TranscriptNormalizer({})
    entries = [utterance(text=f"line {i}") for i in range(1001)]
    result = normalizer.normalize(bundle(entries), NOW)
    assert len(result[0].value["utterances"]) == 1000
    assert normalizer.normalize(bundle([entries[-1]]), NOW)
    oversized = utterance(text="x" * 64001)
    assert (
        normalizer.normalize(bundle([oversized, utterance(text="survivor")]), NOW)[
            0
        ].value["utterances"][0]["text"]
        == "survivor"
    )
    assert len(normalizer._seen) <= 20000


def test_seen_cache_is_bounded():
    normalizer = TranscriptNormalizer({})
    for chunk in range(21):
        normalizer.normalize(
            bundle([utterance(text=f"{chunk}-{i}") for i in range(1000)]), NOW
        )
    assert len(normalizer._seen) == 20000


def test_collector_routes_transcripts_without_invalid_input_or_duplicate_queue(
    monkeypatch,
):
    monkeypatch.setenv("ZONE_MAP", '{"sofa":"lounge"}')
    batcher = MessageBatcher(SimpleNamespace(), timeout=10)
    now = datetime.now(timezone.utc)
    payload = bundle(
        [{**utterance(), "timestamp": (now - timedelta(seconds=30)).isoformat()}],
        generated_at=now.isoformat(),
    )
    mqtt = SimpleNamespace(payload=json.dumps(payload).encode())
    batcher.on_message(None, None, mqtt)
    batcher.on_message(None, None, mqtt)
    assert batcher.message_queue.qsize() == 1
    message = batcher.message_queue.get_nowait()
    assert message["sensor_type"] == "transcript"
    assert message["zone_id"] == "lounge"
    assert "validation_failed" not in message


def test_context_budget_is_shared_across_microphones_and_rejections_can_retry():
    normalizer = TranscriptNormalizer({})
    first = utterance(text="a" * 40000)
    second = utterance("kitchen", text="b" * 30000)
    results = normalizer.normalize(bundle([first, second]), NOW)
    assert len(results) == 1
    assert (
        normalizer.normalize(bundle([second]), NOW)[0].sensor_id == "microphone.kitchen"
    )


def test_invalid_zone_mapping_does_not_lose_valid_neighbors():
    results = TranscriptNormalizer({"sofa": None}).normalize(
        bundle([utterance(), utterance("other")]), NOW
    )
    assert len(results) == 2
    assert all(message.zone_id == "unknown" for message in results)


def test_freshness_and_history_boundaries_are_inclusive():
    result = TranscriptNormalizer({}).normalize(
        bundle([utterance(seconds=900), utterance(seconds=0)]),
        NOW + timedelta(minutes=5),
    )
    assert len(result[0].value["utterances"]) == 2
