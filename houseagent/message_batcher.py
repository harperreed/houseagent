# ABOUTME: Normalizes and filters incoming sensor events for MQTT batches.
# ABOUTME: Preserves valid observations while containing malformed legacy input.

import time
import json
from queue import Queue, Empty
import structlog
import os
from datetime import datetime, timezone
from houseagent.schemas import SensorMessage, LegacyMessage
from pydantic import ValidationError
from houseagent.noise_filter import NoiseFilter
from houseagent.anomaly_detector import AnomalyDetector
from houseagent.transcripts import TranscriptNormalizer


class MessageBatcher:
    def __init__(self, client, timeout):
        self.logger = structlog.getLogger(__name__)
        self.logger.info("Initialising message batcher")
        self.message_queue = Queue()
        self.last_received_timestamp = time.time()
        self.batch_start_time = 0
        self.timeout = timeout
        self.stopped = False
        self.debug = os.getenv("DEBUG", False)
        self.client = client
        self.last_batch_messages = None

        # Schema validation - load zone mapping from config
        zone_map_str = os.getenv("ZONE_MAP", "{}")
        try:
            self.zone_map = json.loads(zone_map_str)
        except json.JSONDecodeError:
            self.logger.warning("Failed to parse ZONE_MAP, using empty mapping")
            self.zone_map = {}

        self.transcripts = TranscriptNormalizer(self.zone_map)

        # Add filtering components
        self.noise_filter = NoiseFilter()
        self.anomaly_detector = AnomalyDetector()

    def on_message(self, client, userdata, msg):
        received_at = datetime.now(timezone.utc)
        try:
            message = json.loads(msg.payload)
            if (
                isinstance(message, dict)
                and message.get("type") == "raw_transcript_bundle"
            ):
                for sensor_msg in self.transcripts.normalize(message, received_at):
                    self._enqueue(sensor_msg.model_dump(), sensor_msg)
                return
            self.logger.debug(f"Received message: {message}")
        except json.JSONDecodeError:
            self.logger.error(f"Error decoding JSON: {msg.payload}")
            return

        # Validate message
        sensor_msg = None
        try:
            sensor_msg = SensorMessage(**message)
        except ValidationError as sensor_error:
            # Try legacy format if it has old legacy fields OR Home Assistant fields
            has_legacy_fields = any(
                key in message for key in ["sensor", "room", "value"]
            )
            has_home_assistant_fields = "entity_id" in message
            if has_legacy_fields or has_home_assistant_fields:
                try:
                    # Validate as legacy message first
                    legacy = LegacyMessage(**message)
                    normalized = legacy.model_dump(exclude_none=True)
                    if "state" in message:
                        normalized["state"] = message["state"]
                    sensor_msg = SensorMessage.from_legacy(
                        normalized,
                        self.zone_map,
                        default_timestamp=received_at,
                    )
                except (AttributeError, TypeError, ValueError, ValidationError) as e:
                    self.logger.warning(
                        "message.validation_failed", error=str(e), payload=message
                    )
                    message["validation_failed"] = True
                    sensor_msg = None
            else:
                # Not legacy format, mark as validation failed
                self.logger.warning(
                    "message.validation_failed",
                    error=str(sensor_error),
                    payload=message,
                )
                message["validation_failed"] = True
                sensor_msg = None

        self._enqueue(message, sensor_msg)

    def _enqueue(self, message, sensor_msg):
        # Apply filtering if we have valid sensor message
        if sensor_msg:
            if self.noise_filter.should_suppress(sensor_msg):
                self.logger.debug(
                    "message.suppressed",
                    sensor_id=sensor_msg.sensor_id,
                    reason="noise_filter",
                )
                return

            # Convert to dict for modification
            message = sensor_msg.model_dump()

            if self.anomaly_detector.is_anomalous(sensor_msg):
                self.logger.info(
                    "message.anomaly_detected",
                    sensor_id=sensor_msg.sensor_id,
                    score=self.anomaly_detector.score,
                )
                # Add anomaly score to the dict (not the Pydantic model)
                message["value"]["anomaly_score"] = self.anomaly_detector.score

        self.last_received_timestamp = time.time()
        self.message_queue.put(message)

        if not self.batch_start_time:
            self.logger.debug("Starting batch timer")
            self.batch_start_time = self.last_received_timestamp

    def send_batched_messages(self):
        batch = []
        self.logger.info("Sending batched messages")
        while not self.message_queue.empty():
            try:
                self.logger.debug("Getting message from queue")
                batch.append(self.message_queue.get_nowait())
            except Empty:
                break

        if batch:
            self.logger.debug("Batch ready", messages=len(batch))
            output = {"messages": batch}
            json_output = json.dumps(output)

            self.last_batch_messages = json_output

            self.logger.debug("Batch serialized", bytes=len(json_output))

            topic = os.getenv("MESSAGE_BUNDLE_TOPIC", "your/input/topic/here")
            self.client.publish(topic, json_output)

            # Log the sent batched messages at INFO level
            self.logger.info("Sent batched messages", messages=len(batch))

        self.logger.debug("Resetting batch timer")
        self.batch_start_time = None

    def run(self):
        while not self.stopped:
            if self.debug:
                self.logger.debug("Checking for messages")
                self.logger.debug(f"Queue size: {self.message_queue.qsize()}")
                self.logger.debug(f"Batch start time: {self.batch_start_time}")
                self.logger.debug(
                    f"Last received timestamp: {self.last_received_timestamp}"
                )
                if self.batch_start_time:
                    self.logger.debug(
                        f"Timeout remainder: {(time.time() - float(self.batch_start_time))}"
                    )
                self.logger.debug(
                    f"Last message received: {(time.time() - float(self.last_received_timestamp))}"
                )
                self.logger.debug(f"timeout: {self.timeout}")

            if (
                self.batch_start_time
                and (time.time() - self.batch_start_time) >= self.timeout
            ):
                self.logger.debug("Timeout reached")
                self.send_batched_messages()
            if self.debug:
                self.logger.debug("Sleeping for 0.1 seconds")
            time.sleep(0.1)

    def stop(self):
        self.logger.info("Stopping message batcher")
        self.stopped = True
