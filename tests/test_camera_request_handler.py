# ABOUTME: Checks camera requests publish small analysis events after broker acknowledgment.
# ABOUTME: Verifies failure handling and location through the collector and reducer.

import json
from datetime import datetime
from unittest.mock import Mock, patch

import pytest

from houseagent.floor_plan import FloorPlanModel
from houseagent.handlers.camera_request_handler import CameraRequestHandler
from houseagent.message_batcher import MessageBatcher
from houseagent.office_state import OfficeState
from houseagent.schemas import SensorMessage


CAPTURED_AT = "2026-09-22T19:22:32+00:00"


class PublishReceipt:
    def __init__(self, rc=0, published=True):
        self.rc = rc
        self.published = published
        self.wait_timeout = None

    def wait_for_publish(self, timeout):
        self.wait_timeout = timeout

    def is_published(self):
        return self.published


class RecordingMQTT:
    def __init__(self, receipt=None):
        self.receipt = receipt or PublishReceipt()
        self.published = []

    def publish(self, topic, payload, qos=0):
        self.published.append((topic, json.loads(payload), qos))
        return self.receipt


def handler_with_result(result, mqtt=None):
    mqtt = mqtt or RecordingMQTT()
    handler = CameraRequestHandler(FloorPlanModel.load("config/floor_plan.json"), mqtt)
    handler.camera_tool.execute = lambda params: result
    return handler, mqtt


def successful_result(analysis="Two people entering"):
    return {
        "success": True,
        "camera_id": "front_entrance",
        "camera_name": "Front Entrance Cam",
        "zone": "entryway",
        "analysis": analysis,
        "captured_at": CAPTURED_AT,
        "message": "Snapshot analyzed",
    }


def test_camera_request_publishes_analysis_metadata_after_ack():
    handler, mqtt = handler_with_result(successful_result())

    handler.handle_request(json.dumps({"camera_id": "front_entrance"}))

    assert len(mqtt.published) == 1
    topic, payload, qos = mqtt.published[0]
    assert topic == "office/default/1/entryway/camera/front_entrance"
    assert qos == 1
    assert mqtt.receipt.wait_timeout is not None
    assert 0 < mqtt.receipt.wait_timeout <= 30
    assert payload == {
        "entity_id": "camera.front_entrance",
        "state": "snapshot_captured",
        "area": "entryway",
        "site_id": "default",
        "floor": 1,
        "timestamp": CAPTURED_AT,
        "attributes": {
            "zone": "entryway",
            "camera_name": "Front Entrance Cam",
            "vision_analysis": "Two people entering",
            "timestamp": CAPTURED_AT,
        },
    }


@pytest.mark.parametrize("analysis", ["", "   "])
def test_empty_analysis_does_not_publish(analysis):
    handler, mqtt = handler_with_result(successful_result(analysis))

    with patch.object(handler.logger, "error") as error:
        handler.handle_request(json.dumps({"camera_id": "front_entrance"}))

    assert mqtt.published == []
    error.assert_called_once()


def test_failed_capture_does_not_publish_and_logs_error():
    handler, mqtt = handler_with_result({"success": False, "error": "vision failed"})

    with patch.object(handler.logger, "error") as error:
        handler.handle_request(json.dumps({"camera_id": "front_entrance"}))

    assert mqtt.published == []
    assert error.call_args.args[0] == "Camera capture failed"
    assert error.call_args.kwargs["error"] == "vision failed"


def test_unknown_camera_does_not_publish():
    handler, mqtt = handler_with_result(successful_result())
    handler.handle_request(json.dumps({"camera_id": "nonexistent"}))
    assert mqtt.published == []


def test_invalid_json_does_not_publish_and_logs_error():
    handler, mqtt = handler_with_result(successful_result())

    with patch.object(handler.logger, "error") as error:
        handler.handle_request("{'bad': json}")

    assert mqtt.published == []
    assert error.call_args.args[0] == "Failed to handle camera request"


@pytest.mark.parametrize(
    "receipt", [PublishReceipt(rc=1), PublishReceipt(published=False)]
)
def test_missing_publish_ack_logs_failure_without_success(receipt):
    handler, mqtt = handler_with_result(successful_result(), RecordingMQTT(receipt))

    with (
        patch.object(handler.logger, "error") as error,
        patch.object(handler.logger, "info") as info,
    ):
        handler.handle_request(json.dumps({"camera_id": "front_entrance"}))

    assert len(mqtt.published) == 1
    error.assert_called_once()
    assert not any("published" in call.args[0].lower() for call in info.call_args_list)


def test_camera_payload_preserves_location_and_capture_time_through_reducer():
    handler, mqtt = handler_with_result(successful_result())
    handler.floor_plan.zones["entryway"]["floor"] = 4
    handler.handle_request(json.dumps({"camera_id": "front_entrance"}))

    topic, payload, _ = mqtt.published[0]
    collector_mqtt = RecordingMQTT()
    batcher = MessageBatcher(collector_mqtt, timeout=60)
    batcher.on_message(
        collector_mqtt, None, Mock(topic=topic, payload=json.dumps(payload).encode())
    )
    normalized = batcher.message_queue.get_nowait()
    message = SensorMessage.model_validate(normalized)
    event_time = datetime.fromisoformat(message.ts)
    window = OfficeState().observe([message], event_time)[0]

    assert (window.site_id, window.floor, window.zone_id) == ("default", 4, "entryway")
    assert event_time == datetime.fromisoformat(CAPTURED_AT)
