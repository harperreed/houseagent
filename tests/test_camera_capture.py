# ABOUTME: Exercises Home Assistant camera capture and vision analysis through local HTTP servers.
# ABOUTME: Checks image bounds, credential handling, and analysis-only tool results.

import base64
import json
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from houseagent.floor_plan import FloorPlanModel
from houseagent.tools.camera_tool import CameraTool


@pytest.fixture(scope="module")
def sample_images():
    images = {}
    for mime, codec in [("image/jpeg", "mjpeg"), ("image/png", "png")]:
        images[mime] = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=1600x900",
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-vcodec",
                codec,
                "pipe:1",
            ],
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout
    return images


def image_size(image_data):
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-f",
            "image2pipe",
            "-i",
            "pipe:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
        ],
        input=image_data,
        capture_output=True,
        check=True,
        timeout=10,
    )
    stream = json.loads(result.stdout)["streams"][0]
    return stream["width"], stream["height"]


@pytest.fixture
def camera_services(monkeypatch, sample_images):
    state = {
        "ha_status": 200,
        "ha_type": "image/jpeg",
        "ha_body": sample_images["image/jpeg"],
        "ha_length": None,
        "ha_location": None,
        "vision_status": 200,
        "vision_output": "Two people near the desks.",
        "vision_finish_reason": "stop",
        "ha_requests": [],
        "vision_requests": [],
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["ha_requests"].append((self.path, self.headers.get("Authorization")))
            body = state["ha_body"]
            self.send_response(state["ha_status"])
            self.send_header("Content-Type", state["ha_type"])
            if state["ha_location"]:
                self.send_header("Location", state["ha_location"])
            if state["ha_length"] != "omit":
                self.send_header(
                    "Content-Length",
                    str(
                        state["ha_length"]
                        if state["ha_length"] is not None
                        else len(body)
                    ),
                )
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            state["vision_requests"].append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            )
            body = json.dumps(
                {
                    "id": "chatcmpl_camera",
                    "object": "chat.completion",
                    "created_at": 1,
                    "model": "camera-model",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": state["vision_finish_reason"],
                            "message": {
                                "role": "assistant",
                                "content": state["vision_output"],
                            },
                        }
                    ],
                }
            ).encode()
            self.send_response(state["vision_status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("HOME_ASSISTANT_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", "secret-ha-token")
    monkeypatch.setenv("OPENAI_API_KEY", "local-test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")

    plan = FloorPlanModel.load("config/floor_plan.json")
    plan.cameras = [
        {"id": "desk", "name": "Desk", "zone": "lab", "ha_entity_id": "camera.desk"}
    ]
    try:
        yield CameraTool(plan), state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize("mime", ["image/jpeg", "image/png"])
def test_capture_sends_ha_image_to_vision_and_returns_analysis_only(
    camera_services, sample_images, mime
):
    camera, state = camera_services
    state["ha_type"] = mime
    state["ha_body"] = sample_images[mime]

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is True
    assert result["analysis"] == "Two people near the desks."
    assert result["camera_id"] == "desk"
    assert result["zone"] == "lab"
    assert result["captured_at"].endswith("Z")
    assert "snapshot_path" not in result
    assert "image" not in result
    assert state["ha_requests"] == [
        ("/api/camera_proxy/camera.desk", "Bearer secret-ha-token")
    ]
    image_url = state["vision_requests"][0]["messages"][0]["content"][1]["image_url"][
        "url"
    ]
    assert image_url.startswith("data:image/jpeg;base64,")
    assert image_size(base64.b64decode(image_url.split(",", 1)[1])) == (1280, 720)
    assert len(base64.b64decode(image_url.split(",", 1)[1])) < 500_000


def test_small_camera_image_is_not_upscaled(camera_services):
    camera, state = camera_services
    state["ha_body"] = subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=640x480",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=10,
    ).stdout

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is True
    image_url = state["vision_requests"][0]["messages"][0]["content"][1]["image_url"][
        "url"
    ]
    assert image_size(base64.b64decode(image_url.split(",", 1)[1])) == (640, 480)


@pytest.mark.parametrize(
    "entity_id", ["light.desk", "camera.desk/extra", "camera.desk?token=oops"]
)
def test_invalid_camera_entity_is_rejected_before_request(camera_services, entity_id):
    camera, state = camera_services
    camera.floor_plan.cameras[0]["ha_entity_id"] = entity_id

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert state["ha_requests"] == []
    assert state["vision_requests"] == []


@pytest.mark.parametrize(
    "status,mime,body",
    [
        (401, "text/plain", b"secret-ha-token bad"),
        (200, "text/html", b"login page"),
        (200, "image/jpeg", b""),
        (200, "image/jpeg", b"x" * (10 * 1024 * 1024 + 1)),
    ],
)
def test_bad_ha_response_fails_without_leaking_body(
    camera_services, capsys, status, mime, body
):
    camera, state = camera_services
    state.update(ha_status=status, ha_type=mime, ha_body=body)

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert "secret-ha-token" not in str(result)
    assert "secret-ha-token" not in capsys.readouterr().out
    assert state["vision_requests"] == []


def test_redirect_is_not_followed_with_ha_token(camera_services):
    camera, state = camera_services
    state.update(ha_status=302, ha_location="/elsewhere", ha_body=b"")

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert len(state["ha_requests"]) == 1
    assert state["vision_requests"] == []


def test_image_size_is_bounded_when_server_understates_length(camera_services):
    camera, state = camera_services
    state.update(ha_length="omit", ha_body=b"x" * (10 * 1024 * 1024 + 1))

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert "too large" in result["error"]
    assert state["vision_requests"] == []


def test_missing_vision_key_is_a_failure(camera_services, monkeypatch):
    camera, state = camera_services
    camera.openai_client = None
    monkeypatch.delenv("OPENAI_API_KEY")

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert state["vision_requests"] == []


def test_empty_vision_output_is_a_failure(camera_services):
    camera, state = camera_services
    state["vision_output"] = "  "

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False


def test_truncated_vision_output_is_a_failure(camera_services):
    camera, state = camera_services
    state["vision_finish_reason"] = "length"

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert "incomplete" in result["error"]


def test_invalid_image_fails_before_vision_request(camera_services):
    camera, state = camera_services
    state["ha_body"] = b"not a JPEG"

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert state["vision_requests"] == []


def test_vision_http_error_is_safe_failure(camera_services, capsys):
    camera, state = camera_services
    state["vision_status"] = 500

    result = camera.execute({"camera_id": "desk"})

    assert result["success"] is False
    assert "secret-ha-token" not in str(result)
    assert "test image" not in str(result)
    assert "test image" not in capsys.readouterr().out
