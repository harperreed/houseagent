# ABOUTME: Checks the listener's preserved MQTT callback and lifecycle contracts
# ABOUTME: Verifies valid and invalid input become structured signal publications

import json
from datetime import datetime, timedelta, timezone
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


class InspectingJudge:
    def assess(self, window, recent_signals):
        return Judgment(
            category="activity",
            significance="notable",
            narrate=False,
            inspect=True,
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


def door_event(zone_id, sensor_id="door-1", ts=None):
    return SimpleNamespace(
        payload=json.dumps(
            {
                "ts": (ts or NOW).isoformat(),
                "sensor_id": sensor_id,
                "sensor_type": "contact",
                "zone_id": zone_id,
                "value": {"state": "open"},
            }
        ).encode()
    )


def published_topics(client):
    return [topic for topic, _, _ in client.published]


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


def test_inspect_true_publishes_camera_request_for_zone_camera():
    client = Client()
    service = AgentListener(
        client,
        judge=InspectingJudge(),
        house_bot=SimpleNamespace(),
        clock=lambda: NOW,
    )

    service.on_message(client, None, door_event("entryway"))

    requests = [
        payload
        for topic, payload, _ in client.published
        if topic == "houseevents/camera/request"
    ]
    assert requests == [{"camera_id": "front_entrance"}]


def test_no_camera_request_when_zone_has_no_camera():
    client = Client()
    service = AgentListener(
        client,
        judge=InspectingJudge(),
        house_bot=SimpleNamespace(),
        clock=lambda: NOW,
    )

    service.on_message(client, None, door_event("lobby"))

    assert "houseevents/camera/request" not in published_topics(client)


def test_camera_sourced_window_never_requests_a_camera():
    client = Client()
    service = AgentListener(
        client,
        judge=InspectingJudge(),
        house_bot=SimpleNamespace(),
        clock=lambda: NOW,
    )
    camera_event = SimpleNamespace(
        payload=json.dumps(
            {
                "entity_id": "camera.front_entrance",
                "state": "snapshot_captured",
                "area": "entryway",
                "site_id": "default",
                "floor": 1,
                "timestamp": NOW.isoformat(),
                "attributes": {"vision_analysis": "Two people at the door"},
            }
        ).encode()
    )

    service.on_message(client, None, camera_event)

    assert "houseevents/camera/request" not in published_topics(client)


def test_camera_request_respects_per_zone_cooldown():
    client = Client()
    moment = {"now": NOW}
    service = AgentListener(
        client,
        judge=InspectingJudge(),
        house_bot=SimpleNamespace(),
        clock=lambda: moment["now"],
        camera_inspect_cooldown_seconds=300,
    )

    service.on_message(
        client, None, door_event("entryway", sensor_id="door-1", ts=moment["now"])
    )
    moment["now"] = NOW + timedelta(seconds=120)
    service.on_message(
        client, None, door_event("entryway", sensor_id="door-2", ts=moment["now"])
    )
    first = [t for t in published_topics(client) if t == "houseevents/camera/request"]
    assert len(first) == 1

    moment["now"] = NOW + timedelta(seconds=600)
    service.on_message(
        client, None, door_event("entryway", sensor_id="door-3", ts=moment["now"])
    )
    second = [t for t in published_topics(client) if t == "houseevents/camera/request"]
    assert len(second) == 2


def test_full_loop_triggers_then_absorbs_camera_evidence():
    client = Client()
    service = AgentListener(
        client,
        judge=InspectingJudge(),
        house_bot=SimpleNamespace(),
        clock=lambda: NOW,
    )

    service.on_message(client, None, door_event("entryway"))
    triggers = [
        t for t in published_topics(client) if t == "houseevents/camera/request"
    ]
    assert len(triggers) == 1

    before = len(client.published)
    service.on_message(
        client,
        None,
        SimpleNamespace(
            payload=json.dumps(
                {
                    "entity_id": "camera.front_entrance",
                    "state": "snapshot_captured",
                    "area": "entryway",
                    "site_id": "default",
                    "floor": 1,
                    "timestamp": NOW.isoformat(),
                    "attributes": {
                        "vision_analysis": "Two people are standing at the door.",
                        "image_base64": "data:image/jpeg;base64,ZmFrZQ==",
                    },
                }
            ).encode()
        ),
    )
    new = client.published[before:]

    assert "activity" in [payload["kind"] for _, payload, _ in new]

    observations = [
        obs
        for _, payload, _ in new
        if payload["kind"] == "observation"
        for obs in payload["observations"]
    ]
    assert any(
        "vision_analysis" in obs["value"].get("attributes", {}) for obs in observations
    )

    assert [t for t, _, _ in new if t == "houseevents/camera/request"] == []
