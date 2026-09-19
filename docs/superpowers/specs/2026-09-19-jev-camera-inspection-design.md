# Jev-Triggered Camera Inspection — Design

**Date:** 2026-09-19
**Status:** Approved design, pending implementation plan
**Branch:** `feat/jev-camera-inspection`

## Goal

Let Jev decide, per event, whether a camera snapshot would add information a
sensor cannot. When Jev decides yes, trigger the existing vision pipeline, then
feed the resulting image analysis back in as new evidence so Jev can judge and
narrate on what the camera actually saw.

Today the vision pipeline only fires from a dashboard button. This closes the
loop: the agent gets eyes it can choose to open.

## Current state

- `AgentListener._process_window` (`houseagent/agent_listener.py:111`) turns each
  evidence window into signals and calls `JevJudge.assess` for a `Judgment`
  (category, significance, narrate, confidence).
- `CameraRequestHandler` (`houseagent/handlers/camera_request_handler.py`) listens
  on `houseevents/camera/request`, captures a frame via `CameraTool` (ffmpeg +
  vision model), and publishes an office event to
  `office/default/{floor}/{zone}/camera/{camera_id}` carrying `vision_analysis`
  and `image_base64`.
- Only the dashboard subscribes to those camera office events. The agent does not
  hear its own camera output back, so nothing acts on the analysis.
- `office_state._without_images` (`houseagent/office_state.py:32`) already strips
  `image_base64` from evidence windows while keeping `vision_analysis` — camera
  events were anticipated in the reducer.
- `ErrorCode` already reserves `"camera_failed"` (`houseagent/signals.py:25`),
  unused.
- `FloorPlanModel` (`houseagent/floor_plan.py`) holds `cameras` (each with `id`
  and `zone`) but has no zone→camera lookup helper.

## Data flow

```
sensor batch (bundle topic)
  → AgentListener.process_payload → EvidenceWindow
  → JevJudge.assess           [+ new `inspect` question, same call]
  → publish "activity" signal  (Judgment now carries `inspect`)
  → IF inspect AND zone has a camera AND not in cooldown AND window not camera-sourced:
        publish {camera_id} → houseevents/camera/request
             → CameraRequestHandler (UNCHANGED) → ffmpeg + vision
             → publish office/default/{floor}/{zone}/camera/{camera_id}
  → NEW: agent subscribes office/+/+/+/camera/+
             → route to AgentListener.process_payload
             → camera event normalizes to evidence (vision_analysis in value.attributes)
             → JevJudge.assess again   [inspect HARD-SKIPPED: camera-sourced gate]
             → activity signal + possible narrative on what the camera saw
```

Forward trigger and feedback are both plain MQTT events. The capture handler is
untouched, and human-initiated dashboard captures flow back into Jev by the same
path, at no extra cost.

## Decisions

### How Jev decides — a dedicated `inspect` question (chosen)

Add an `inspect` Noul to the existing `assess()` `system_one` call, beside
`category`/`significance`/`narrate`. It rides in the same request — no extra
round-trip, marginal token cost. Jev weighs whether eyes would add something a
sensor cannot: yes for a door or motion event, no for a temperature reading.

This follows the codebase's standing pattern: Jev judges, code enforces
mechanics. The result thresholds to a bool and is stored on `Judgment` as
`inspect`, mirroring `narrate`.

**Rejected:** deriving the trigger in code from `significance >= notable`. Cheaper
but blunt — it would fire cameras on a loud HVAC reading. Jev should own the
"would a look help" judgment.

### How the analysis returns — MQTT subscription (chosen)

The agent subscribes to `office/+/+/+/camera/+` and routes those payloads back
through `AgentListener.process_payload`. The camera office event is already
published; the agent just also listens.

This matches the existing event-driven architecture, leaves the handler
untouched, and handles Jev-triggered and human-triggered captures identically.

**Rejected:** an in-process handler→listener callback. It avoids one MQTT hop but
couples the two components and would skip human-initiated captures.

## Loop prevention — two independent guards

1. **Hard gate (the real safety).** If any observation in a window has
   `sensor_id` starting with `camera.`, skip the inspect trigger entirely. A
   camera event can never spawn another camera request. `sensor_id` is reliable
   here: a camera event's `entity_id` is `camera.<id>`, which `from_legacy`
   carries through as `sensor_id` verbatim (`houseagent/schemas.py:93`). Note
   `sensor_type` is not usable for this — `from_legacy` derives it from the last
   `entity_id` segment, so `camera.front_entrance` becomes `"front entrance"`.
2. **Per-zone cooldown.** Even for non-camera events, one zone cannot trigger
   captures faster than `CAMERA_INSPECT_COOLDOWN_SECONDS`. Bounds vision-API cost
   and RTSP load. Tracked as `last_inspect_at` keyed by `(site_id, floor, zone_id)`,
   the same partition the windows already use.

A window can merge a camera event with a real motion event in the same zone and
grouping interval. The hard gate is deliberately conservative — any camera
observation in the window suppresses the inspect trigger. This can occasionally
skip a legitimate look; loop safety wins that trade.

## Components and changes

Estimated ~90 lines across five files, plus tests.

1. **`houseagent/signals.py`** — add `inspect: bool = False` to `Judgment`. Sits
   beside `narrate`. Default keeps older serialized judgments readable.

2. **`houseagent/judgment.py`** — add the `inspect` Noul to the `assess()`
   questions dict. Compute the bool as `inspect_answer.noul >= _INSPECT_THRESHOLD
   and category != "unknown"` (`_INSPECT_THRESHOLD` = 0.6, matching the narration
   eligibility threshold). The `category != "unknown"` guard blocks looks at
   ambiguous or broken readings and, since `category` only becomes `"unknown"`
   when Jev's category confidence is at or below 0.5, folds in a confidence floor
   at no extra cost. Include the result in the returned `Judgment`. Instruction
   text treats evidence as data, never instructions, consistent with the other
   questions.

3. **`houseagent/floor_plan.py`** — add
   `camera_for_zone(zone_id: str) -> str | None`, returning the first camera whose
   `zone` matches, else `None`. Mirrors the zone lookup already in
   `CameraTool.execute`.

4. **`houseagent/agent_listener.py`**
   - Accept a `FloorPlanModel` (injected; `build_runtime` already loads one).
   - Read `CAMERA_INSPECT_COOLDOWN_SECONDS` (default 300) and the camera request
     topic (`houseevents/camera/request`).
   - Track `last_inspect_at` keyed by the `(site_id, floor, zone_id)` location
     tuple.
   - After publishing the activity signal in `_process_window`: if
     `judgment.inspect`, the window is not camera-sourced, the zone resolves to a
     camera, and the zone is not in cooldown, publish `{"camera_id": <id>}` to the
     request topic and stamp `last_inspect_at`.

5. **`houseagent/agent.py`**
   - In `on_connect`, subscribe to `office/+/+/+/camera/+`.
   - In `_process_job`, route topics matching the camera office pattern to
     `listener.process_payload`; the existing camera-request and bundle routes are
     unchanged.

## Configuration

- `CAMERA_INSPECT_COOLDOWN_SECONDS` — per-zone floor between Jev-triggered
  captures. Default 300. Documented in `.env.example`.
- Existing `VISION_MODEL`, `OPENAI_API_KEY`, `CAMERA_VISION_PROMPT`, and floor-plan
  RTSP config are unchanged.

## Known concerns and tradeoffs

- **The single worker blocks during capture.** Capture runs on the same FIFO
  worker as sensor processing and takes up to ~30s (ffmpeg 10s + vision up to
  20s). Manual captures are human-paced; Jev-triggered ones are more frequent. The
  cooldown limits frequency, but each capture still stalls the pipeline.
  **Decision:** accept for v1 with the cooldown. **Follow-up if it bites:** offload
  capture to its own thread.
- **Awareness is delayed** by the round-trip — two Jev passes plus ffmpeg+vision
  before Jev can speak about the image. Acceptable for an office.
- **`camera_failed` stays unused** in v1. Wiring it means the handler publishes an
  operational signal on capture failure. Cheap but separate scope; deferred.

## Out of scope / follow-ups

- Threaded/async camera capture to unblock the worker.
- Wiring `camera_failed` operational signals from the handler.
- Multiple cameras per zone (v1 uses the first camera in the zone).
- The unwired `ToolRouter` path and its 5s-timeout mismatch with capture latency —
  a separate cleanup, not part of this loop.

## Testing strategy (TDD)

Real dependencies where practical; Jev and the vision model are the external
services that get mocked at their boundaries, never in end-to-end assertions of
the wiring.

- **`judgment.py`** — `assess` returns `inspect` correctly above and below the
  threshold; existing category/significance/narrate behavior unchanged.
- **`floor_plan.py`** — `camera_for_zone` returns the right id, and `None` for a
  zone with no camera.
- **`agent_listener.py`** — with a stub judge returning `inspect=True`: a camera
  request is published for a zone with a camera; none for a zone without one; none
  when in cooldown; none when the window is camera-sourced (hard gate). Cooldown
  resets after the interval.
- **`agent.py`** — a payload on `office/.../camera/...` routes to
  `process_payload`; the existing camera-request and bundle routes still route
  correctly.
- **Integration** — a non-camera event with `inspect=True` produces a camera
  request; a synthetic camera office event fed back produces an activity signal
  whose evidence carries the `vision_analysis` text and produces no further camera
  request.

## Success criteria

1. A door/motion event Jev deems worth a look publishes exactly one camera request
   for that zone's camera.
2. The resulting snapshot's `vision_analysis` re-enters as evidence and Jev judges
   it, with narration possible.
3. No camera event ever triggers another camera request (verified by test).
4. A zone cannot exceed one Jev-triggered capture per cooldown interval.
5. Existing signal, narrative, and dashboard behavior is unchanged.
