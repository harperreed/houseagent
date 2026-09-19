# ABOUTME: Integrates message batching with strict sensor validation and signals
# ABOUTME: Exercises real application flow with provider-boundary test doubles

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from houseagent.agent_listener import AgentListener
from houseagent.message_batcher import MessageBatcher
from houseagent.signals import Judgment


def sensor(now):
    return {
        "ts": now.isoformat(),
        "sensor_id": "door-1",
        "sensor_type": "contact",
        "zone_id": "lobby",
        "value": {"state": "open"},
    }


class Client:
    def __init__(self):
        self.calls = []

    def publish(self, topic, payload, qos=0):
        self.calls.append((topic, payload, qos))
        return Receipt()


class Receipt:
    rc = 0

    def wait_for_publish(self, timeout):
        pass

    def is_published(self):
        return True


class Judge:
    def assess(self, window, recent_signals):
        return Judgment(
            category="activity",
            significance="notable",
            narrate=False,
            confidence=0.9,
            model="jev-test",
        )


def test_batcher_output_runs_through_real_listener_logic():
    now = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)
    collector_client = Client()
    batcher = MessageBatcher(collector_client, timeout=60)
    batcher.on_message(
        collector_client,
        None,
        SimpleNamespace(payload=json.dumps(sensor(now)).encode()),
    )
    batcher.send_batched_messages()
    batch_payload = collector_client.calls[0][1]

    agent_client = Client()
    listener = AgentListener(
        agent_client,
        judge=Judge(),
        house_bot=SimpleNamespace(),
        clock=lambda: now,
    )
    listener.process_payload(batch_payload)

    payloads = [
        json.loads(payload)
        for topic, payload, _ in agent_client.calls
        if topic == "houseevents/office/signals"
    ]
    assert [payload["kind"] for payload in payloads] == [
        "observation",
        "activity",
    ]
    assert payloads[1]["evidence_ids"] == payloads[0]["evidence_ids"]


def test_flagged_invalid_sensor_does_not_discard_valid_sibling():
    now = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)
    client = Client()
    batcher = MessageBatcher(client, timeout=60)
    batcher.on_message(client, None, SimpleNamespace(payload=b'{"bad":true}'))
    batcher.on_message(
        client,
        None,
        SimpleNamespace(payload=json.dumps(sensor(now)).encode()),
    )

    batcher.send_batched_messages()

    published = client.calls[0][1]
    agent_client = Client()
    listener = AgentListener(
        agent_client,
        judge=Judge(),
        house_bot=SimpleNamespace(),
        clock=lambda: now,
    )
    listener.process_payload(published)

    results = [json.loads(payload) for _, payload, _ in agent_client.calls]
    assert any(item["kind"] == "observation" for item in results)
    assert any(item.get("error_code") == "invalid_input" for item in results)
