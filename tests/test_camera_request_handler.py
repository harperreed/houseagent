# ABOUTME: Checks camera request routing and published sensor envelopes.
# ABOUTME: Verifies location and capture time survive the collector boundary.

import json
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from houseagent.handlers.camera_request_handler import CameraRequestHandler
from houseagent.floor_plan import FloorPlanModel
from houseagent.message_batcher import MessageBatcher
from houseagent.office_state import OfficeState
from houseagent.schemas import SensorMessage


def test_camera_request_handler_valid_request():
    """Test handler processes valid camera request and publishes office sensor event"""
    started_at = datetime.now(timezone.utc)
    floor_plan = FloorPlanModel.load("config/floor_plan.json")
    mqtt_client = Mock()
    handler = CameraRequestHandler(floor_plan, mqtt_client)

    request_payload = json.dumps(
        {
            "camera_id": "front_entrance",
            "zone": "entryway",
            "timestamp": "2025-10-14T12:00:00Z",
            "source": "dashboard",
        }
    )

    with patch("houseagent.tools.camera_tool.CameraTool.execute") as mock_execute:
        mock_execute.return_value = {
            "success": True,
            "camera_id": "front_entrance",
            "zone": "entryway",
            "analysis": "Two people entering",
            "snapshot_path": "/tmp/test.jpg",
        }

        with patch("builtins.open", create=True) as mock_open:
            mock_open.return_value.__enter__.return_value.read.return_value = (
                b"fake_image_data"
            )

            handler.handle_request(request_payload)

    # Verify MQTT publish called with office sensor format
    assert mqtt_client.publish.called
    topic = mqtt_client.publish.call_args[0][0]
    assert topic == "office/default/1/entryway/camera/front_entrance"

    payload = json.loads(mqtt_client.publish.call_args[0][1])
    assert payload["entity_id"] == "camera.front_entrance"
    assert payload["state"] == "snapshot_captured"
    assert "image_base64" in payload["attributes"]
    assert payload["area"] == "entryway"
    assert datetime.fromisoformat(payload["timestamp"]) >= started_at
    assert payload["timestamp"] == payload["attributes"]["timestamp"]


def test_camera_request_handler_invalid_camera():
    """Test handler ignores invalid camera_id"""
    floor_plan = FloorPlanModel.load("config/floor_plan.json")
    mqtt_client = Mock()
    handler = CameraRequestHandler(floor_plan, mqtt_client)

    request_payload = json.dumps(
        {
            "camera_id": "nonexistent",
            "zone": "nowhere",
            "timestamp": "2025-10-14T12:00:00Z",
        }
    )

    handler.handle_request(request_payload)

    # Should not publish anything for invalid camera
    assert not mqtt_client.publish.called


def test_camera_request_handler_invalid_json():
    """Test handler gracefully handles malformed JSON payload"""
    floor_plan = FloorPlanModel.load("config/floor_plan.json")
    mqtt_client = Mock()
    handler = CameraRequestHandler(floor_plan, mqtt_client)

    # Invalid JSON payload
    invalid_payload = "{'bad': json with missing quotes}"

    handler.handle_request(invalid_payload)

    # Should not crash and should not publish anything
    assert not mqtt_client.publish.called


def test_camera_request_handler_file_read_error():
    """Test handler handles file read errors gracefully"""
    floor_plan = FloorPlanModel.load("config/floor_plan.json")
    mqtt_client = Mock()
    handler = CameraRequestHandler(floor_plan, mqtt_client)

    request_payload = json.dumps(
        {
            "camera_id": "front_entrance",
            "zone": "entryway",
            "timestamp": "2025-10-14T12:00:00Z",
            "source": "dashboard",
        }
    )

    with patch("houseagent.tools.camera_tool.CameraTool.execute") as mock_execute:
        mock_execute.return_value = {
            "success": True,
            "camera_id": "front_entrance",
            "zone": "entryway",
            "analysis": "Two people entering",
            "snapshot_path": "/tmp/nonexistent.jpg",
        }

        with patch("builtins.open", side_effect=FileNotFoundError("File not found")):
            handler.handle_request(request_payload)

    # Should not publish when file cannot be read
    assert not mqtt_client.publish.called


def test_camera_payload_preserves_location_through_batcher_and_reducer():
    floor_plan = FloorPlanModel.load("config/floor_plan.json")
    floor_plan.zones["entryway"]["floor"] = 4
    camera_mqtt = Mock()
    handler = CameraRequestHandler(floor_plan, camera_mqtt)

    with patch("houseagent.tools.camera_tool.CameraTool.execute") as execute:
        execute.return_value = {
            "success": True,
            "snapshot_path": "/tmp/test.jpg",
            "analysis": "Door open.",
        }
        with patch("builtins.open", create=True) as opened:
            opened.return_value.__enter__.return_value.read.return_value = b"image"
            handler.handle_request(json.dumps({"camera_id": "front_entrance"}))

    topic, payload = camera_mqtt.publish.call_args.args
    collector_mqtt = Mock()
    batcher = MessageBatcher(collector_mqtt, timeout=60)
    batcher.on_message(
        collector_mqtt,
        None,
        Mock(topic=topic, payload=payload.encode()),
    )
    normalized = batcher.message_queue.get_nowait()
    message = SensorMessage.model_validate(normalized)
    event_time = datetime.fromisoformat(message.ts)
    window = OfficeState().observe([message], event_time)[0]

    assert (window.site_id, window.floor, window.zone_id) == (
        "default",
        4,
        "entryway",
    )
