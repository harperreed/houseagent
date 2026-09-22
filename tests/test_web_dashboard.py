# ABOUTME: Checks dashboard MQTT classification and web routes.
# ABOUTME: Verifies structured signals reach the intended dashboard view.

import json
import os
import pytest
import sys
from paho.mqtt.client import topic_matches_sub
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# Set TESTING env var before importing web_dashboard to prevent MQTT connection at import time
os.environ["TESTING"] = "1"

# Add project root to path to import web_dashboard
sys.path.insert(0, str(Path(__file__).parent.parent))
from web_dashboard import app
import web_dashboard


@pytest.fixture
def empty_buffer(monkeypatch):
    with web_dashboard.buffer_lock:
        web_dashboard.message_buffer.clear()
    monkeypatch.setattr(web_dashboard, "event_sequence", 0, raising=False)
    monkeypatch.setattr(web_dashboard, "event_epoch", "run-a", raising=False)
    yield
    with web_dashboard.buffer_lock:
        web_dashboard.message_buffer.clear()


def receive(topic, payload):
    web_dashboard.on_message(
        None, None, SimpleNamespace(topic=topic, payload=json.dumps(payload).encode())
    )


def read_event(chunk):
    lines = chunk.decode().splitlines()
    return lines[0].removeprefix("id: "), json.loads(lines[1].removeprefix("data: "))


def next_event(chunks):
    while True:
        chunk = next(chunks)
        if not chunk.startswith(b":"):
            return read_event(chunk)


def test_empty_stream_connects_immediately(client, empty_buffer, monkeypatch):
    monkeypatch.setattr(
        web_dashboard.time,
        "sleep",
        lambda _: (_ for _ in ()).throw(AssertionError("stream did not open")),
    )
    stream = client.get("/stream", buffered=False)
    assert next(iter(stream.response)) == b": connected\n\n"
    assert stream.headers["Cache-Control"] == "no-cache"
    stream.close()


def test_camera_topic_has_one_subscription():
    class Subscriber:
        def __init__(self):
            self.topics = []

        def subscribe(self, topic):
            self.topics.append(topic)

    subscriber = Subscriber()
    web_dashboard.on_connect(subscriber, None, None, 0, None)
    assert (
        sum(
            topic_matches_sub(topic, "office/site/floor/zone/camera/result")
            for topic in subscriber.topics
        )
        == 1
    )


def test_stream_replays_history_then_continues_after_full_buffer_rollover(
    client, empty_buffer, monkeypatch
):
    for number in range(100):
        receive("office/site/floor/zone/sensor/temp", {"number": number})

    stream = client.get("/stream", buffered=False)
    chunks = iter(stream.response)
    ids = [next_event(chunks)[0] for _ in range(100)]
    assert ids == [f"run-a:{number}" for number in range(1, 101)]

    def add_next_message(_seconds):
        receive("office/site/floor/zone/camera/result", {"number": 100})

    monkeypatch.setattr(web_dashboard.time, "sleep", add_next_message)
    event_id, data = next_event(chunks)
    assert event_id == "run-a:101"
    assert data["id"] == event_id
    assert data["type"] == "camera"
    assert data["payload"] == {"number": 100}
    stream.close()


def test_stream_resumes_after_last_event_id_and_replays_after_restart(
    client, empty_buffer
):
    receive("office/site/floor/zone/camera/result", {"number": 1})
    receive("houseevents/office/signals", {"number": 2})
    receive("houseevents/ai/publish", {"number": 3})

    resumed = client.get(
        "/stream", headers={"Last-Event-ID": "run-a:1"}, buffered=False
    )
    resumed_chunks = iter(resumed.response)
    assert [next_event(resumed_chunks)[0] for _ in range(2)] == ["run-a:2", "run-a:3"]
    resumed.close()

    restarted = client.get(
        "/stream", headers={"Last-Event-ID": "old-run:2"}, buffered=False
    )
    assert next_event(iter(restarted.response))[0] == "run-a:1"
    restarted.close()

    invalid = client.get(
        "/stream", headers={"Last-Event-ID": "garbage"}, buffered=False
    )
    assert next_event(iter(invalid.response))[0] == "run-a:1"
    invalid.close()


def test_messages_and_status_preserve_event_data(client, empty_buffer, monkeypatch):
    monkeypatch.setattr(web_dashboard, "broker", "example-broker")
    receive(
        "office/site/floor/zone/camera/result",
        {"capture_time": "2026-09-22T12:00:00Z", "analysis": "clear"},
    )
    receive(
        "houseevents/office/signals",
        {"category": "activity", "judgment": {"narrate": True}},
    )

    messages = client.get("/api/messages").get_json()
    assert [item["type"] for item in messages] == ["camera", "office_signal"]
    assert messages[0]["payload"]["analysis"] == "clear"
    assert messages[1]["payload"]["judgment"] == {"narrate": True}
    assert [item["id"] for item in messages] == ["run-a:1", "run-a:2"]

    status = client.get("/api/status")
    assert status.status_code == 200
    assert status.get_json()["broker"] == "example-broker"
    assert status.get_json()["buffer_size"] == 2
    assert client.get("/").status_code == 200


def test_notification_topic_is_classified_exactly(monkeypatch):
    monkeypatch.setenv("NOTIFICATION_TOPIC", "office/site/narrative")
    assert (
        web_dashboard.classify_message_type("office/site/narrative", "hello")
        == "ai_response"
    )
    assert (
        web_dashboard.classify_message_type("office/site/narrative/other", "hello")
        == "office_sensor"
    )
    assert web_dashboard.classify_message_type("other/ai/publish", "hello") == "sensor"


def test_structured_signal_topic_is_classified_before_generic_office_topic(monkeypatch):
    from web_dashboard import classify_message_type

    monkeypatch.setenv("SIGNAL_TOPIC", "office/test/signals")
    assert (
        classify_message_type("office/test/signals", {"kind": "activity"})
        == "office_signal"
    )


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


def test_camera_capture_endpoint(client):
    """Test /api/camera/capture publishes MQTT request"""
    with patch("web_dashboard.mqtt_client") as mock_mqtt:
        response = client.post(
            "/api/camera/capture",
            json={"camera_id": "front_entrance", "zone": "entryway"},
        )

        assert response.status_code == 200
        data = json.loads(response.data)
        assert data["success"] is True

        # Verify MQTT publish called
        assert mock_mqtt.publish.called
        topic = mock_mqtt.publish.call_args[0][0]
        assert topic == "houseevents/camera/request"


def test_camera_refresh_all_endpoint(client):
    """Test /api/camera/refresh_all publishes requests for all cameras"""
    with patch("web_dashboard.mqtt_client") as mock_mqtt:
        with patch("web_dashboard.app") as mock_app:
            # Mock floor plan with 2 cameras
            mock_app.config = {
                "CAMERAS": [
                    {"id": "cam1", "zone": "zone1"},
                    {"id": "cam2", "zone": "zone2"},
                ]
            }

            response = client.post("/api/camera/refresh_all")

            assert response.status_code == 200
            data = json.loads(response.data)
            assert data["requested"] == 2

            # Should publish 2 requests
            assert mock_mqtt.publish.call_count == 2
