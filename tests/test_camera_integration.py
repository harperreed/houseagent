# ABOUTME: Exercises camera capture and vision with local HTTP services.
# ABOUTME: Verifies the resulting MQTT event contains analysis without image bytes.

import base64
import json
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from houseagent.floor_plan import FloorPlanModel
from houseagent.handlers.camera_request_handler import CameraRequestHandler


def camera_image():
    """Generate a real JPEG large enough to exercise the resize."""
    return subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=1920x1080",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout


def image_dimensions(image):
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-f",
            "image2pipe",
            "-i",
            "pipe:0",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
        ],
        input=image,
        check=True,
        capture_output=True,
    )
    stream = json.loads(result.stdout)["streams"][0]
    return stream["width"], stream["height"]


class CameraServices(BaseHTTPRequestHandler):
    requests = []
    image = b""

    def do_GET(self):
        self.__class__.requests.append((self.path, self.headers.get("Authorization")))
        if (
            self.path
            != "/api/camera_proxy/camera.door_aa5a_entry_high_resolution_channel"
        ):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(self.image)))
        self.end_headers()
        self.wfile.write(self.image)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.__class__.requests.append((self.path, body))
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        response = {
            "id": "chatcmpl_camera_test",
            "object": "chat.completion",
            "created_at": 1,
            "model": "gpt-5.6-luna",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Two people entering"},
                }
            ],
        }
        encoded = json.dumps(response).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format, *args):
        pass


class AcknowledgedMQTT:
    rc = 0

    def __init__(self):
        self.events = []

    def publish(self, topic, payload, qos=0):
        self.events.append((topic, json.loads(payload), qos))
        return self

    def wait_for_publish(self, timeout):
        assert timeout > 0

    def is_published(self):
        return True


def test_camera_capture_and_vision_publish_analysis_only(monkeypatch):
    CameraServices.requests = []
    CameraServices.image = camera_image()
    server = ThreadingHTTPServer(("127.0.0.1", 0), CameraServices)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("HOME_ASSISTANT_URL", base_url)
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", "local-ha-token")
    monkeypatch.setenv("OPENAI_API_KEY", "local-vision-key")
    monkeypatch.setenv("OPENAI_BASE_URL", f"{base_url}/v1")
    try:
        mqtt = AcknowledgedMQTT()
        handler = CameraRequestHandler(
            FloorPlanModel.load("config/floor_plan.json"), mqtt
        )

        handler.handle_request(json.dumps({"camera_id": "front_entrance"}))

        assert len(mqtt.events) == 1
        topic, event, qos = mqtt.events[0]
        assert topic == "office/default/1/entryway/camera/front_entrance"
        assert qos == 1
        assert event["attributes"]["vision_analysis"] == "Two people entering"
        assert event["timestamp"] == event["attributes"]["timestamp"]
        assert "image_base64" not in event["attributes"]
        assert "snapshot_path" not in event["attributes"]
        assert CameraServices.requests[0] == (
            "/api/camera_proxy/camera.door_aa5a_entry_high_resolution_channel",
            "Bearer local-ha-token",
        )
        path, request = CameraServices.requests[1]
        assert path == "/v1/chat/completions"
        assert request["reasoning_effort"] == "low"
        image_url = request["messages"][0]["content"][1]["image_url"]["url"]
        assert image_url.startswith("data:image/jpeg;base64,")
        processed_image = base64.b64decode(image_url.partition(",")[2])
        assert processed_image.startswith(b"\xff\xd8")
        assert processed_image != CameraServices.image
        width, height = image_dimensions(processed_image)
        assert (width, height) == (1280, 720)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
