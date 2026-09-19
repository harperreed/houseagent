# ABOUTME: Runs the complete evidence, judgment, draft, review, and publish path
# ABOUTME: Uses boundary doubles while validating real reducer and envelope logic

import json
from datetime import datetime, timezone

from houseagent.agent_listener import AgentListener
from houseagent.signals import Judgment


def test_full_approved_narrative_path_links_all_signal_layers(monkeypatch):
    now = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)
    monkeypatch.setenv("NOTIFICATION_TOPIC", "office/text")

    class Client:
        def __init__(self):
            self.calls = []

        def publish(self, topic, payload, qos):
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
                category="equipment",
                significance="notable",
                narrate=True,
                confidence=0.94,
                model="jev-integration",
            )

        def review(self, window, text, recent_narratives):
            return text == "Door opened. A modest workout for the hinge."

    class Writer:
        def generate_response(self, current_state, last_state, message_history=None):
            assert current_state["observations"][0]["sensor_id"] == "door-1"
            assert last_state == []
            return "Door opened. A modest workout for the hinge."

    client = Client()
    listener = AgentListener(
        client, judge=Judge(), house_bot=Writer(), clock=lambda: now
    )
    listener.process_payload(
        json.dumps(
            {
                "ts": now.isoformat(),
                "sensor_id": "door-1",
                "sensor_type": "contact",
                "zone_id": "lobby",
                "value": {"state": "open"},
            }
        )
    )

    structured = [
        json.loads(payload)
        for topic, payload, _ in client.calls
        if topic == "houseevents/office/signals"
    ]
    assert [signal["kind"] for signal in structured] == [
        "observation",
        "activity",
        "narrative",
    ]
    assert structured[2]["parent_signal_id"] == structured[1]["id"]
    assert client.calls[-1] == (
        "office/text",
        "Door opened. A modest workout for the hinge.",
        1,
    )
