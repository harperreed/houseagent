# ABOUTME: Guards the removal of OpenAI-based significance and response filtering
# ABOUTME: Ensures narration begins only after an affirmative Jev judgment

import json
from datetime import datetime, timezone

from houseagent.agent_listener import AgentListener
from houseagent.house_bot import HouseBot
from houseagent.signals import Judgment


def test_writer_exposes_no_significance_filter():
    assert not hasattr(HouseBot, "should_respond")


def test_negative_jev_narration_decision_never_invokes_writer():
    now = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)

    class Client:
        def publish(self, topic, payload, qos):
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
                significance="routine",
                narrate=False,
                confidence=0.9,
                model="jev-test",
            )

    class Writer:
        def generate_response(self, *args):
            raise AssertionError("writer called without Jev approval")

    listener = AgentListener(
        Client(), judge=Judge(), house_bot=Writer(), clock=lambda: now
    )
    listener.process_payload(
        json.dumps(
            {
                "ts": now.isoformat(),
                "sensor_id": "motion-1",
                "sensor_type": "motion",
                "zone_id": "lobby",
                "value": {"active": True},
            }
        )
    )
