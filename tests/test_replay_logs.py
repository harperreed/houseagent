# ABOUTME: Verifies safe parsing and bounded selection of Docker agent logs.
# ABOUTME: Exercises the offline replay's real loopback MQTT publication path.

from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace
from uuid import uuid4

import paho.mqtt.client as mqtt
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from houseagent.agent_listener import AgentListener
from houseagent.signals import Judgment
from scripts.replay_logs import (
    ReplayParseError,
    TopicRecorder,
    build_parser,
    isolated_broker,
    parse_log_line,
    read_log,
    replay_passed,
    topic_environment,
    validate_paths,
)


def log_line(payload_repr: str, timestamp: str = "2026-09-17T13:30:00.123456789Z"):
    return f"{timestamp} house-agent [debug] Message: {payload_repr}\n"


def test_parse_log_line_preserves_receipt_clock_and_original_payload():
    payload = b'{"messages":[{"entity_id":"sensor.temperature"}]}'

    record = parse_log_line(log_line(repr(payload)), batch_index=7, line_number=3)

    assert record is not None
    assert record.batch_index == 7
    assert record.line_number == 3
    assert record.received_at.isoformat() == "2026-09-17T13:30:00.123456+00:00"
    assert record.payload == payload
    assert record.message_count == 1


@pytest.mark.parametrize(
    "payload_repr",
    [
        "__import__('os').system('false')",
        repr("not bytes"),
        repr(b"not json"),
        repr(b'{"messages":"not a list"}'),
        repr(b'{"other":[]}'),
    ],
)
def test_parse_log_line_rejects_unsafe_or_invalid_payloads(payload_repr):
    with pytest.raises(ReplayParseError):
        parse_log_line(log_line(payload_repr), batch_index=0, line_number=1)


def test_read_log_uses_marker_batch_indices_and_tracks_selected_parse_errors(tmp_path):
    source = tmp_path / "agent.log"
    source.write_text(
        "unrelated line\n"
        + log_line(repr(b'{"messages":[]}'))
        + log_line("not-python")
        + log_line(repr(b'{"messages":[1,2]}'))
        + log_line(repr(b'{"messages":[3]}'))
    )

    records, errors = read_log(source, start=1, limit=2)

    assert [record.batch_index for record in records] == [2]
    assert records[0].message_count == 2
    assert errors == [
        {
            "batch_index": 1,
            "line_number": 3,
            "error": "payload is not a Python literal",
        }
    ]


def test_cli_defaults_are_bounded_and_log_is_required():
    parser = build_parser()
    args = parser.parse_args(["--log", "agent.log"])

    assert args.log == Path("agent.log")
    assert args.start == 0
    assert args.limit == 40
    assert args.output == Path(".scratch/replay-logs.json")
    with pytest.raises(SystemExit):
        parser.parse_args([])
    with pytest.raises(SystemExit):
        parser.parse_args(["--log", "agent.log", "--start", "-1"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--log", "agent.log", "--limit", "0"])


@pytest.mark.parametrize(
    ("parse_errors", "operational_errors", "expected"),
    [
        ([], {}, True),
        ([], {"invalid_input": 3}, True),
        ([{"error": "bad"}], {}, False),
        ([], {"publish_failed": 1}, False),
        ([], {"processing_failed": 1}, False),
        ([], {"judgment_failed": 1}, False),
    ],
)
def test_replay_status_allows_only_known_invalid_input(
    parse_errors, operational_errors, expected
):
    assert replay_passed(parse_errors, operational_errors) is expected


def test_output_and_broker_log_cannot_overwrite_input(tmp_path):
    source = tmp_path / "agent.log"
    source.write_text("capture")

    with pytest.raises(ValueError, match="overwrite input"):
        validate_paths(source, source)
    broker_source = tmp_path / "agent.broker.log"
    broker_source.write_text("capture")
    with pytest.raises(ValueError, match="overwrite input"):
        validate_paths(broker_source, tmp_path / "agent.json")


@pytest.mark.skipif(shutil.which("mosquitto") is None, reason="mosquitto unavailable")
def test_listener_publications_use_real_loopback_broker(tmp_path):
    class QuietJudge:
        def assess(self, window, recent_signals):
            return Judgment(
                category="activity",
                significance="routine",
                narrate=False,
                confidence=0.9,
                model="jev-test",
            )

    prefix = f"validation/{uuid4().hex}"
    topics = {
        "SIGNAL_TOPIC": f"{prefix}/signals",
        "NOTIFICATION_TOPIC": f"{prefix}/narrative",
    }
    recorder = TopicRecorder(
        topics["SIGNAL_TOPIC"],
        topics["NOTIFICATION_TOPIC"],
        f"{prefix}/barrier",
    )
    with isolated_broker(tmp_path / "broker.log") as port, topic_environment(topics):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        client.on_connect = recorder.on_connect
        client.on_subscribe = recorder.on_subscribe
        client.on_message = recorder.on_message
        try:
            client.connect("127.0.0.1", port)
            client.loop_start()
            assert recorder.subscribed.wait(5)
            listener = AgentListener(
                client,
                judge=QuietJudge(),
                house_bot=SimpleNamespace(),
                clock=lambda: datetime(2026, 9, 17, 13, 30, tzinfo=timezone.utc),
            )
            listener.process_payload(
                b'{"messages":[{"ts":"2026-09-17T13:30:00Z",'
                b'"sensor_id":"door","sensor_type":"contact",'
                b'"zone_id":"office","value":{"state":"open"}}]}'
            )
            recorder.drain(client)
        finally:
            client.disconnect()
            client.loop_stop()

    assert [signal["kind"] for signal in recorder.signals] == [
        "observation",
        "activity",
    ]
