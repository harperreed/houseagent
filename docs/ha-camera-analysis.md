# Home Assistant camera analysis

Doctor Biz approved replacing RTSP capture and image-bearing MQTT events with
Home Assistant snapshots, direct vision analysis, and metadata-only MQTT events.
The dashboard is not part of this change. No snapshot server or cache is needed.

## Contract

- The existing floor plan is the camera mapping table. Each camera has an
  `ha_entity_id` verified against the live Home Assistant entity list.
- `HOME_ASSISTANT_URL` and `HOME_ASSISTANT_TOKEN` configure authenticated
  `GET /api/camera_proxy/<entity_id>` requests. Credentials stay in ignored
  environment configuration, not MQTT or image URLs.
- Capture stays in memory, has a timeout and size limit, and rejects redirects.
- Images are resized within 1280 by 1280 pixels and encoded as JPEG before
  calling the configured vision model through Chat Completions.
- MQTT retains the existing camera event envelope, location, and camera identity.
  It carries capture time and nonempty analysis, never photo bytes, local paths,
  or photo URLs. Failed analysis produces no successful camera observation.
- Camera publication uses QoS 1 and waits for broker acknowledgment on the worker.
  Jev continues to receive the camera observation through the existing subscription.

## Live investigation

Home Assistant returned a 933,740-byte JPEG for the Den camera. All seven named
floor-plan cameras have matching available entities. The old camera events were
about 2.4 MB after base64 encoding; broker logs reported oversized packets.

The configured OpenAI-compatible proxy returned HTTP 500 for Luna Responses
requests even without an image. Chat Completions with low reasoning worked for
text but rejected a full-size saved camera image. Resizing the same image to
1280 pixels wide (108,979 bytes) produced a nonempty Luna response with finish
reason `stop`. A 640-pixel variant also worked. These probes isolate a working
request format; they do not reveal the proxy's internal error or precise size
limit. Keep Luna and use the verified request format, with no automatic fallback.

## Verification and deployment plan

Use TDD for capture, provider request format, and metadata/acknowledgment behavior.
Run `scripts/check` and independent review. Validate the complete production
classes with real HA, vision, and an isolated broker before deployment. Do not
inject a request or test notification into office MQTT. Preserve the disabled
final-review setting. Deploy only HouseAgent and observe natural traffic.

Sources: [Home Assistant REST API](https://developers.home-assistant.io/docs/api/rest/)
and [Luna model capabilities](https://developers.openai.com/api/docs/models/gpt-5.6-luna).

## Verification evidence

The real HA/vision/isolated-MQTT/Jev scenario passed on September 22. The Den
analysis event was 563 bytes, contained no image data or paths, and survived
normalization into Jev evidence. Jev classified this sample as unknown/routine
and declined narration; delivery does not imply that every camera view is worth
speaking about. The local test used an SSH tunnel because direct HA access from
the development machine failed. No office MQTT request or notification was injected.

Independent review found no blocking issues. Capture time records receipt from
Home Assistant, not a hardware frame timestamp; upstream cached images cannot
be detected by this implementation.

## Deployment

Canonical validation passed: 260 tests, Ruff, and mypy. Commit hooks passed.
Commit `f777f9f` deployed to `/home/harper/docker/houseagent` on branch
`fix/ha-camera-analysis`. Only HouseAgent was rebuilt and recreated, at
19:39:32 UTC on September 22. Startup confirmed MQTT connection and final
narrative review disabled. All seven camera entries use HA entities.

Previous image: `houseagent-house-agent:before-ha-camera-20260922`.
Previous environment: `.env.before-ha-camera-20260922` beside the live `.env`.
Rollback also needs the old floor-plan configuration from commit `386b4af`,
because the old image expects RTSP entries instead of HA entity mappings.
