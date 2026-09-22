# ABOUTME: MQTT handler for dashboard camera capture requests
# ABOUTME: Captures snapshots via CameraTool and publishes office sensor events

import json
import structlog
from houseagent.floor_plan import FloorPlanModel
from houseagent.tools.camera_tool import CameraTool


class CameraRequestHandler:
    """Handles camera capture requests from dashboard via MQTT"""

    CAMERA_REQUEST_TOPIC = "houseevents/camera/request"
    PUBLISH_ACK_TIMEOUT = 10

    def __init__(self, floor_plan: FloorPlanModel, mqtt_client):
        self.logger = structlog.get_logger(__name__)
        self.floor_plan = floor_plan
        self.mqtt_client = mqtt_client
        self.camera_tool = CameraTool(floor_plan)

    def subscribe(self):
        """Subscribe to camera request topic"""
        self.mqtt_client.subscribe(self.CAMERA_REQUEST_TOPIC)
        self.logger.info(
            "Subscribed to camera requests", topic=self.CAMERA_REQUEST_TOPIC
        )

    def handle_request(self, payload: str):
        """Process camera capture request and publish office sensor event"""
        try:
            request = json.loads(payload)
            camera_id = request.get("camera_id")

            # Find camera in floor plan
            camera = next(
                (c for c in self.floor_plan.cameras if c["id"] == camera_id), None
            )
            if not camera:
                self.logger.warning("Invalid camera_id", camera_id=camera_id)
                return

            # Execute camera capture
            result = self.camera_tool.execute({"camera_id": camera_id})

            if not result.get("success"):
                self.logger.error(
                    "Camera capture failed",
                    camera_id=camera_id,
                    error=result.get("error"),
                )
                return

            analysis = result.get("analysis")
            if not isinstance(analysis, str) or not analysis.strip():
                self.logger.error("Camera analysis unavailable", camera_id=camera_id)
                return

            # Build office sensor event
            zone = camera.get("zone", "unknown")
            floor = self.floor_plan.zones.get(zone, {}).get("floor", 1)
            topic = f"office/default/{floor}/{zone}/camera/{camera_id}"
            captured_at = result["captured_at"]

            event = {
                "entity_id": f"camera.{camera_id}",
                "state": "snapshot_captured",
                "area": zone,
                "site_id": "default",
                "floor": floor,
                "timestamp": captured_at,
                "attributes": {
                    "zone": zone,
                    "camera_name": camera.get("name", camera_id),
                    "vision_analysis": analysis,
                    "timestamp": captured_at,
                },
            }

            # Publish to office sensor topic
            publish = self.mqtt_client.publish(topic, json.dumps(event), qos=1)
            if publish.rc != 0:
                self.logger.error(
                    "Camera event publish failed",
                    camera_id=camera_id,
                    reason="MQTT publish was not accepted",
                )
                return
            publish.wait_for_publish(self.PUBLISH_ACK_TIMEOUT)
            if not publish.is_published():
                self.logger.error(
                    "Camera event publish failed",
                    camera_id=camera_id,
                    reason="MQTT publish acknowledgment timed out",
                )
                return
            self.logger.info(
                "Camera snapshot published", camera_id=camera_id, topic=topic
            )

        except Exception as e:
            self.logger.error("Failed to handle camera request", error=str(e))
