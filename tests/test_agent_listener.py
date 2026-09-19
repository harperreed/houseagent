# ABOUTME: Checks the listener's preserved MQTT callback and lifecycle contracts
# ABOUTME: Verifies valid and invalid input become structured signal publications

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from houseagent.agent_listener import AgentListener
from houseagent.signals import Judgment


NOW = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)


class Client:
    def __init__(self):
        self.published = []

    def publish(self, topic, payload, qos=0):
        self.published.append((topic, json.loads(payload), qos))
        return Receipt()


class Receipt:
    rc = 0

    def wait_for_publish(self, timeout):
        pass

    def is_published(self):
        return True


class QuietJudge:
    def assess(self, window, recent_signals):
        return Judgment(
            category="equipment",
            significance="routine",
            narrate=False,
            confidence=0.9,
            model="jev-test",
        )


def listener(client):
    return AgentListener(
        client,
        judge=QuietJudge(),
        house_bot=SimpleNamespace(),
        clock=lambda: NOW,
    )


def test_mqtt_callback_publishes_observation_before_activity():
    client = Client()
    service = listener(client)
    msg = SimpleNamespace(
        payload=json.dumps(
            {
                "ts": NOW.isoformat(),
                "sensor_id": "door-1",
                "sensor_type": "contact",
                "zone_id": "lobby",
                "value": {"state": "open"},
            }
        ).encode()
    )

    service.on_message(client, None, msg)

    assert [payload["kind"] for _, payload, _ in client.published] == [
        "observation",
        "activity",
    ]
    assert all(qos == 1 for _, _, qos in client.published)


def test_invalid_json_emits_structured_operational_signal():
    client = Client()
    service = listener(client)

    service.on_message(client, None, SimpleNamespace(payload=b"not-json"))

    assert client.published[0][1]["error_code"] == "invalid_input"


def test_stop_sets_flag():
    service = listener(Client())
    service.stop()
    assert service.stopped
