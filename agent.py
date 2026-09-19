# ABOUTME: Runs the MQTT office-signal service and routes callbacks to one worker
# ABOUTME: Initializes network resources in main and drains accepted work on shutdown

from __future__ import annotations

import os
import signal
from threading import Event
from typing import Any

from dotenv import load_dotenv
import paho.mqtt.client as mqtt
import structlog

from houseagent.agent_listener import AgentListener
from houseagent.floor_plan import FloorPlanModel
from houseagent.handlers.camera_request_handler import CameraRequestHandler
from houseagent.worker import MessageWorker


logger = structlog.get_logger(__name__)
_JOB_SEPARATOR = b"\0"


def queue_size_from_env() -> int:
    raw = os.getenv("MAX_QUEUE_SIZE", "100")
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError("MAX_QUEUE_SIZE must be an integer") from error
    if value < 1:
        raise ValueError("MAX_QUEUE_SIZE must be positive")
    return value


class AgentRuntime:
    """Own callbacks and the single FIFO that protects the MQTT network loop."""

    def __init__(
        self,
        client: Any,
        *,
        listener: AgentListener | Any,
        camera_handler: CameraRequestHandler | Any,
        max_queue_size: int,
    ) -> None:
        self.client = client
        self.listener = listener
        self.camera_handler = camera_handler
        self.bundle_topic = os.getenv("MESSAGE_BUNDLE_TOPIC", "your/input/topic/here")
        self.camera_office_topic = "office/+/+/+/camera/+"
        self.worker = MessageWorker(
            self._process_job,
            self.listener.report_operational,
            max_queue_size=max_queue_size,
        )

    def on_connect(
        self,
        client: Any,
        userdata: Any,
        flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        del userdata, flags, properties
        logger.info("mqtt.connected", reason_code=reason_code)
        client.subscribe(self.bundle_topic)
        client.subscribe(self.camera_office_topic)
        self.camera_handler.subscribe()

    def on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        del client, userdata
        topic = str(msg.topic).encode("utf-8")
        payload = bytes(msg.payload)
        self.worker.submit(topic + _JOB_SEPARATOR + payload)

    @staticmethod
    def on_disconnect(
        client: Any,
        userdata: Any,
        disconnect_flags: Any,
        reason_code: Any,
        properties: Any,
    ) -> None:
        del client, userdata, disconnect_flags, properties
        logger.info("mqtt.disconnected", reason_code=reason_code)
        if reason_code != 0:
            logger.error("mqtt.unexpected_disconnect", reason_code=reason_code)

    def _process_job(self, job: bytes) -> None:
        topic_bytes, payload = job.split(_JOB_SEPARATOR, 1)
        topic = topic_bytes.decode("utf-8")
        if topic == self.camera_handler.CAMERA_REQUEST_TOPIC:
            self.camera_handler.handle_request(payload.decode("utf-8"))
        else:
            self.listener.process_payload(payload)

    def shutdown(self) -> None:
        """Stop accepting work, drain it, then close the MQTT transport."""
        self.worker.stop()
        self.listener.stop()
        self.client.loop_stop()
        self.client.disconnect()


def build_runtime(client: Any) -> AgentRuntime:
    floor_plan_path = os.getenv("FLOOR_PLAN_PATH", "config/floor_plan.json")
    floor_plan = FloorPlanModel.load(floor_plan_path)
    listener = AgentListener(client, floor_plan=floor_plan)
    camera_handler = CameraRequestHandler(floor_plan, client)
    return AgentRuntime(
        client,
        listener=listener,
        camera_handler=camera_handler,
        max_queue_size=queue_size_from_env(),
    )


def build_client() -> mqtt.Client:
    client_id = os.getenv("MQTT_AGENT_CLIENT_ID", "housebot-agent")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id)
    client.reconnect_delay_set(min_delay=1, max_delay=120)
    username = os.getenv("MQTT_USERNAME")
    password = os.getenv("MQTT_PASSWORD")
    if username and password:
        client.username_pw_set(username, password)
        logger.info("mqtt.auth_configured", username=username)
    return client


def main() -> None:
    load_dotenv()
    client = build_client()
    runtime = build_runtime(client)
    client.on_connect = runtime.on_connect
    client.on_message = runtime.on_message
    client.on_disconnect = runtime.on_disconnect

    broker = os.getenv("MQTT_BROKER_ADDRESS", "localhost")
    port = int(os.getenv("MQTT_PORT", "1883"))
    keepalive = int(os.getenv("MQTT_KEEP_ALIVE_INTERVAL", "60"))
    stop_requested = Event()

    def request_stop(signum: int, frame: Any) -> None:
        del signum, frame
        stop_requested.set()

    previous_sigterm = signal.signal(signal.SIGTERM, request_stop)
    logger.info("mqtt.connecting", broker=broker, port=port, keepalive=keepalive)
    try:
        client.connect(broker, port, keepalive)
        client.loop_start()
        while not stop_requested.wait(0.5):
            pass
    except KeyboardInterrupt:
        stop_requested.set()
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm)
        runtime.shutdown()


if __name__ == "__main__":
    main()
