# ABOUTME: Covers listener normalization, configured topics, and publish failures
# ABOUTME: Replaces permissive legacy prose tests with strict signal-boundary checks

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from houseagent.agent_listener import AgentListener
from houseagent.signals import Judgment


NOW = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)


class Judge:
    def assess(self, window, recent_signals):
        return Judgment(
            category="environment",
            significance="routine",
            narrate=False,
            confidence=0.9,
            model="jev-test",
        )


class Client:
    def __init__(self, rc=0):
        self.rc = rc
        self.published = []

    def publish(self, topic, payload, qos):
        self.published.append((topic, json.loads(payload), qos))
        return Receipt(self.rc)


class Receipt:
    def __init__(self, rc):
        self.rc = rc

    def wait_for_publish(self, timeout):
        pass

    def is_published(self):
        return self.rc == 0


def make_listener(client):
    return AgentListener(
        client,
        judge=Judge(),
        house_bot=SimpleNamespace(),
        clock=lambda: NOW,
    )


def test_configured_signal_topic_is_used(monkeypatch):
    monkeypatch.setenv("SIGNAL_TOPIC", "test/signals")
    client = Client()
    service = make_listener(client)
    event = {
        "ts": NOW.isoformat(),
        "sensor_id": "temperature-1",
        "sensor_type": "temperature",
        "zone_id": "lab",
        "value": {"celsius": 22.0},
    }

    service.process_payload(json.dumps(event))

    assert {topic for topic, _, _ in client.published} == {"test/signals"}


def test_recognized_legacy_event_is_normalized_but_arbitrary_json_is_rejected():
    client = Client()
    service = make_listener(client)

    service.process_payload(
        json.dumps(
            {
                "entity_id": "sensor.temperature",
                "timestamp": NOW.isoformat(),
                "area": "lab",
                "to_state": "72",
            }
        )
    )
    service.process_payload(json.dumps({"sensors": [{"value": 72}]}))

    payloads = [payload for _, payload, _ in client.published]
    assert payloads[0]["kind"] == "observation"
    assert payloads[-1]["error_code"] == "invalid_input"


def test_operational_publish_rejection_is_contained(capsys):
    service = make_listener(Client(rc=4))

    service.process_payload("not-json")

    assert "operational_signal.publish_failed" in capsys.readouterr().out
