# ABOUTME: Captures Home Assistant camera images for vision analysis.
# ABOUTME: Returns camera observations without storing or publishing image bytes.

import base64
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import structlog
from openai import APIStatusError, OpenAI

from houseagent.floor_plan import FloorPlanModel


MAX_IMAGE_BYTES = 10 * 1024 * 1024
CAMERA_ENTITY = re.compile(r"camera\.[a-z0-9_]+\Z")


class CameraCaptureError(Exception):
    """A camera capture failure safe to report without response data."""


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class CameraTool:
    """Capture Home Assistant camera images and analyze them with vision."""

    def __init__(self, floor_plan: FloorPlanModel):
        self.logger = structlog.get_logger(__name__)
        self.floor_plan = floor_plan

        api_key = os.getenv("OPENAI_API_KEY")
        self.openai_client = (
            OpenAI(api_key=api_key, timeout=20, max_retries=0) if api_key else None
        )

        prompt_path = os.getenv("CAMERA_VISION_PROMPT", "prompts/camera_vision.txt")
        try:
            with open(prompt_path) as f:
                self.vision_prompt_template = f.read()
        except FileNotFoundError:
            self.logger.warning(f"Camera vision prompt not found: {prompt_path}")
            default_prompt = (
                Path(__file__).resolve().parents[2] / "prompts/camera_vision.txt"
            )
            self.vision_prompt_template = default_prompt.read_text()

        if not self.floor_plan.cameras or not any(
            c.get("ha_entity_id") for c in self.floor_plan.cameras
        ):
            self.logger.warning("No Home Assistant cameras configured in floor plan")

    def execute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Capture and analyze a camera selected by camera_id or zone_id."""
        zone_id = params.get("zone_id")
        camera_id = params.get("camera_id")

        camera = None
        if camera_id:
            camera = next(
                (c for c in self.floor_plan.cameras if c["id"] == camera_id), None
            )
        elif zone_id:
            cameras = [c for c in self.floor_plan.cameras if c.get("zone") == zone_id]
            camera = cameras[0] if cameras else None

        if not camera:
            return {
                "success": False,
                "error": f"No camera found for zone={zone_id}, camera_id={camera_id}",
            }

        entity_id = camera.get("ha_entity_id")
        if not entity_id:
            return {
                "success": False,
                "error": f"Camera {camera['id']} has no Home Assistant entity configured",
            }

        try:
            if not self.openai_client:
                raise CameraCaptureError("OpenAI API key is not configured")
            image_data, _ = self._capture_snapshot(entity_id)
            captured_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            image_data = self._prepare_image(image_data)
            analysis = self._analyze_image(image_data, "image/jpeg", camera)
            return {
                "success": True,
                "camera_id": camera["id"],
                "camera_name": camera.get("name", camera["id"]),
                "zone": camera["zone"],
                "captured_at": captured_at,
                "analysis": analysis,
                "message": f"Snapshot from {camera.get('name', camera['id'])} in {camera['zone']}: {analysis}",
            }
        except CameraCaptureError as exc:
            self.logger.error(
                "Camera snapshot failed", camera_id=camera["id"], error=str(exc)
            )
            return {"success": False, "error": str(exc)}

    def _capture_snapshot(self, entity_id: str) -> tuple[bytes, str]:
        """Fetch one bounded camera image from Home Assistant into memory."""
        if not CAMERA_ENTITY.fullmatch(entity_id):
            raise CameraCaptureError("Invalid Home Assistant camera entity ID")

        base_url = os.getenv("HOME_ASSISTANT_URL", "").rstrip("/")
        token = os.getenv("HOME_ASSISTANT_TOKEN")
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise CameraCaptureError("Home Assistant URL is not configured correctly")
        if not token:
            raise CameraCaptureError("Home Assistant token is not configured")

        request = Request(
            f"{base_url}/api/camera_proxy/{entity_id}",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "image/jpeg, image/png",
            },
        )
        try:
            with build_opener(_NoRedirects()).open(request, timeout=10) as response:
                media_type = response.headers.get_content_type()
                if media_type not in {"image/jpeg", "image/png"}:
                    raise CameraCaptureError(
                        "Home Assistant returned an unsupported image type"
                    )
                declared_size = response.headers.get("Content-Length")
                if declared_size and int(declared_size) > MAX_IMAGE_BYTES:
                    raise CameraCaptureError("Home Assistant camera image is too large")
                image_data = response.read(MAX_IMAGE_BYTES + 1)
        except HTTPError as exc:
            raise CameraCaptureError(
                f"Home Assistant camera request failed (HTTP {exc.code})"
            ) from None
        except (URLError, TimeoutError, OSError):
            raise CameraCaptureError("Home Assistant camera request failed") from None
        except ValueError:
            raise CameraCaptureError(
                "Home Assistant returned an invalid image size"
            ) from None

        if not image_data:
            raise CameraCaptureError("Home Assistant returned an empty image")
        if len(image_data) > MAX_IMAGE_BYTES:
            raise CameraCaptureError("Home Assistant camera image is too large")
        return image_data, media_type

    def _prepare_image(self, image_data: bytes) -> bytes:
        """Resize a camera image in memory to fit 1280 pixels and encode JPEG."""
        try:
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-i",
                    "pipe:0",
                    "-vf",
                    "scale='min(1280,iw)':'min(1280,ih)':force_original_aspect_ratio=decrease",
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "pipe:1",
                ],
                input=image_data,
                capture_output=True,
                check=True,
                timeout=10,
            )
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
            raise CameraCaptureError("Camera image processing failed") from None
        if not result.stdout or len(result.stdout) > MAX_IMAGE_BYTES:
            raise CameraCaptureError("Camera image processing failed")
        return result.stdout

    def _analyze_image(self, image_data: bytes, media_type: str, camera: Dict) -> str:
        """Describe captured image bytes using the configured vision model."""
        if not self.openai_client:
            raise CameraCaptureError("OpenAI API key is not configured")

        image_encoded = base64.b64encode(image_data).decode("ascii")
        prompt = self.vision_prompt_template.format(
            camera_name=camera.get("name", camera["id"]),
            zone_name=camera.get("zone", "unknown"),
        )
        try:
            response = self.openai_client.chat.completions.create(
                model=os.getenv("VISION_MODEL", "gpt-5.6-luna"),
                reasoning_effort="low",
                max_completion_tokens=1024,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{media_type};base64,{image_encoded}",
                                    "detail": "auto",
                                },
                            },
                        ],
                    }
                ],
            )
        except APIStatusError as exc:
            self.logger.error(
                "Image analysis HTTP failure",
                camera_id=camera["id"],
                status_code=exc.status_code,
                request_id=exc.request_id,
            )
            raise CameraCaptureError("Vision analysis request failed") from None
        except Exception as exc:
            self.logger.error(
                "Image analysis failed",
                camera_id=camera["id"],
                error_type=type(exc).__name__,
            )
            raise CameraCaptureError("Vision analysis request failed") from None

        if not response.choices or response.choices[0].finish_reason != "stop":
            raise CameraCaptureError("Vision analysis was incomplete")
        analysis = (response.choices[0].message.content or "").strip()
        if not analysis:
            raise CameraCaptureError("Vision analysis returned no text")
        self.logger.info("Image analyzed", camera_id=camera["id"], analysis=analysis)
        return analysis

    def get_description(self) -> str:
        """Tool description for AI."""
        available_cameras = ", ".join(
            [f"{c['id']} ({c['zone']})" for c in self.floor_plan.cameras]
        )
        return f"""Capture and analyze a Home Assistant camera image.

        Available cameras: {available_cameras}

        Usage:
        - get_camera_snapshot(zone_id="hack_area") - snapshot from zone's first camera
        - get_camera_snapshot(camera_id="hack_area") - snapshot from specific camera

        Returns camera observations and capture time."""
