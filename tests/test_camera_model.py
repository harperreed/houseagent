# ABOUTME: Checks camera requests through the real OpenAI SDK and a local HTTP server.
# ABOUTME: Verifies model selection and image serialization without calling office cameras.

import base64
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from houseagent.floor_plan import FloorPlanModel
from houseagent.tools.camera_tool import CameraTool


@pytest.mark.parametrize("override", [None, "camera-model-override"])
def test_camera_uses_vision_model_and_sends_image(monkeypatch, override):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            requests.append(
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
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": "An empty room.",
                            },
                        }
                    ],
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("OPENAI_API_KEY", "local-http-test")
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.delenv("VISION_MODEL", raising=False)
    if override:
        monkeypatch.setenv("VISION_MODEL", override)
    try:
        camera = CameraTool(FloorPlanModel.load("config/floor_plan.json"))
        assert (
            camera._analyze_image(
                b"fixture-image", "image/jpeg", {"id": "test", "zone": "lab"}
            )
            == "An empty room."
        )
        assert requests[0]["model"] == (override or "gpt-5.6-luna")
        assert requests[0]["reasoning_effort"] == "low"
        assert requests[0]["max_completion_tokens"] == 1024
        assert requests[0]["messages"][0]["content"][1]["image_url"] == (
            {
                "url": "data:image/jpeg;base64,"
                + base64.b64encode(b"fixture-image").decode(),
                "detail": "auto",
            }
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_missing_camera_override_uses_shared_observation_prompt(
    tmp_path, monkeypatch, capsys
):
    from pathlib import Path

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("CAMERA_VISION_PROMPT", str(tmp_path / "missing.txt"))
    camera = CameraTool(FloorPlanModel.load("config/floor_plan.json"))
    assert (
        camera.vision_prompt_template == Path("prompts/camera_vision.txt").read_text()
    )
    assert "Camera vision prompt not found" in capsys.readouterr().out
