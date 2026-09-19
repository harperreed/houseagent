# ABOUTME: Verifies MQTT callbacks enqueue bounded background work and drain cleanly
# ABOUTME: Guards import safety plus batch and camera routing through one FIFO worker

import importlib
import importlib.util
from pathlib import Path
import sys
from threading import Event, Thread
from types import SimpleNamespace


class Client:
    def __init__(self):
        self.calls = []

    def subscribe(self, topic):
        self.calls.append(("subscribe", topic))

    def loop_stop(self):
        self.calls.append(("loop_stop",))

    def disconnect(self):
        self.calls.append(("disconnect",))


class Listener:
    def __init__(self):
        self.payloads = []
        self.errors = []
        self.done = Event()

    def process_payload(self, payload):
        self.payloads.append(payload)
        self.done.set()

    def report_operational(self, code):
        self.errors.append(code)

    def stop(self):
        pass


class CameraHandler:
    CAMERA_REQUEST_TOPIC = "houseevents/camera/request"

    def __init__(self):
        self.payloads = []
        self.done = Event()

    def subscribe(self):
        pass

    def handle_request(self, payload):
        self.payloads.append(payload)
        self.done.set()


def import_agent():
    sys.modules.pop("agent", None)
    spec = importlib.util.spec_from_file_location(
        "agent", Path(__file__).parents[1] / "agent.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["agent"] = module
    spec.loader.exec_module(module)
    return module


def test_import_does_not_create_mqtt_client_or_connect(monkeypatch):
    import paho.mqtt.client as mqtt

    def forbidden(*args, **kwargs):
        raise AssertionError("network resource created during import")

    monkeypatch.setattr(mqtt, "Client", forbidden)
    imported = import_agent()

    assert callable(imported.main)


def test_callbacks_route_batch_and_camera_through_worker_and_drain(monkeypatch):
    agent = import_agent()

    monkeypatch.setenv("MESSAGE_BUNDLE_TOPIC", "office/batches")
    client = Client()
    listener = Listener()
    camera = CameraHandler()
    runtime = agent.AgentRuntime(
        client,
        listener=listener,
        camera_handler=camera,
        max_queue_size=4,
    )
    try:
        runtime.on_message(
            client,
            None,
            SimpleNamespace(topic="office/batches", payload=b'{"messages":[]}'),
        )
        runtime.on_message(
            client,
            None,
            SimpleNamespace(
                topic=camera.CAMERA_REQUEST_TOPIC,
                payload=b'{"camera_id":"front_entrance"}',
            ),
        )
        assert listener.done.wait(2)
        assert camera.done.wait(2)
    finally:
        runtime.shutdown()

    assert listener.payloads == [b'{"messages":[]}']
    assert camera.payloads == ['{"camera_id":"front_entrance"}']
    assert client.calls[-2:] == [("loop_stop",), ("disconnect",)]


def test_queue_size_environment_must_be_positive(monkeypatch):
    agent = import_agent()

    monkeypatch.setenv("MAX_QUEUE_SIZE", "0")
    try:
        agent.queue_size_from_env()
    except ValueError as error:
        assert "MAX_QUEUE_SIZE" in str(error)
    else:
        raise AssertionError("zero queue size was accepted")


def test_shutdown_keeps_network_alive_until_queued_publish_is_acknowledged(monkeypatch):
    agent = import_agent()
    from datetime import datetime, timezone
    import json

    from houseagent.agent_listener import AgentListener
    from houseagent.signals import Judgment

    publish_started = Event()
    acknowledge = Event()

    class Receipt:
        rc = 0

        def wait_for_publish(self, timeout):
            publish_started.set()
            assert acknowledge.wait(timeout)

        def is_published(self):
            return acknowledge.is_set()

    class PublishingClient(Client):
        def publish(self, topic, payload, qos):
            return Receipt()

    class Judge:
        def assess(self, window, recent_signals):
            return Judgment(
                category="activity",
                significance="routine",
                narrate=False,
                confidence=0.9,
                model="jev-test",
            )

    now = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)
    client = PublishingClient()
    listener = AgentListener(
        client,
        judge=Judge(),
        house_bot=SimpleNamespace(),
        clock=lambda: now,
    )
    runtime = agent.AgentRuntime(
        client,
        listener=listener,
        camera_handler=CameraHandler(),
        max_queue_size=2,
    )
    runtime.on_message(
        client,
        None,
        SimpleNamespace(
            topic="office/batches",
            payload=json.dumps(
                {
                    "ts": now.isoformat(),
                    "sensor_id": "door-1",
                    "sensor_type": "contact",
                    "zone_id": "lobby",
                    "value": {"state": "open"},
                }
            ).encode(),
        ),
    )
    shutdown = Thread(target=runtime.shutdown)
    shutdown.start()
    assert publish_started.wait(2)
    assert ("loop_stop",) not in client.calls

    acknowledge.set()
    shutdown.join(2)

    assert not shutdown.is_alive()
    assert client.calls[-2:] == [("loop_stop",), ("disconnect",)]


def test_on_connect_subscribes_to_bundle_and_camera_office_topics(monkeypatch):
    agent = import_agent()
    monkeypatch.setenv("MESSAGE_BUNDLE_TOPIC", "office/batches")
    client = Client()
    runtime = agent.AgentRuntime(
        client,
        listener=Listener(),
        camera_handler=CameraHandler(),
        max_queue_size=4,
    )

    runtime.on_connect(client, None, None, 0, None)

    subscribed = [call[1] for call in client.calls if call[0] == "subscribe"]
    assert "office/batches" in subscribed
    assert "office/+/+/+/camera/+" in subscribed


def test_camera_office_event_routes_to_listener(monkeypatch):
    agent = import_agent()
    monkeypatch.setenv("MESSAGE_BUNDLE_TOPIC", "office/batches")
    client = Client()
    listener = Listener()
    runtime = agent.AgentRuntime(
        client,
        listener=listener,
        camera_handler=CameraHandler(),
        max_queue_size=4,
    )
    try:
        runtime.on_message(
            client,
            None,
            SimpleNamespace(
                topic="office/default/1/entryway/camera/front_entrance",
                payload=b'{"entity_id":"camera.front_entrance"}',
            ),
        )
        assert listener.done.wait(2)
    finally:
        runtime.shutdown()

    assert listener.payloads == [b'{"entity_id":"camera.front_entrance"}']
