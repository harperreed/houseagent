# Project notes

The intended product is office signals; narrative is one optional signal. Doctor
Biz wants Jev to own decisions and judgment, and favors small changes over a
rewrite. See `docs/office-signals-audit.md` for the initial audit and proposal.

The locked ONNX Runtime dependency does not install on Python 3.14. The audit
baseline passed with `uv run --python 3.13 --locked pytest -q` (138 tests).
The existing camera test named end-to-end mocks capture and MQTT; passing it is
not evidence of live operation.

Doctor Biz approved structured signals plus Jev judgment on 2026-09-19 and asked
to update stale model choices. Official docs and the account model list confirm
`gpt-5.6-terra` for narrative and `gpt-5.6-luna` for vision. Use the independent
`NARRATIVE_MODEL` and `VISION_MODEL` settings; OpenAI does not judge significance.

Use the project-pinned Ruff via `uv run ruff`, not a globally resolved `uvx ruff`.
The pinned baseline passes. `scripts/check` is the local gate; the live scenario
uses a disposable local broker and validation topics, never office output topics.

QoS 1 publish acceptance is not broker delivery: wait for PUBACK from the worker,
never the MQTT callback. Start narrative cooldown after confirmed text delivery.
Real Jev review is conservative; the live scenario can validly emit no narrative,
so distinguish successful generation/review from observed narrative acceptance.

Generate missing legacy timestamps from the captured batch receipt time; a later
clock read can make them appear future-dated. The collector ignores MQTT topic
location, so camera envelopes must carry site/floor/zone through normalization.
Contain timestamp parse failures at the collector callback boundary.

Live HouseAgent runs on SSH host `192.168.23.123` (`officetools`) in Docker
containers `house-agent` and `sensor-collector`. Read logs for calibration;
keep raw captures in ignored `.scratch/calibration`, never in Git.
Live Home Assistant attributes may be opaque string representations of enum-keyed
dictionaries. Preserve them as `attributes.source_text`; never evaluate them.
Legacy area `"None"` means unknown and must not merge unrelated sensors.
Doctor Biz wants occasional narrative highlights: a few useful or funny lines per
hour, while structured signals keep recording activity.

Calibrated narration defaults to a 1,200-second cooldown. Jev eligibility and
subjective value use 0.6; grounding stays 0.8 and repetition stays at most 0.2.
Use `scripts/replay-logs` for bounded historical replay with real APIs and a
disposable loopback broker. Known `media_change` payloads remain unsupported and
produce invalid-input signals. Small replay samples do not guarantee future cadence.

The September 20 occupancy-off finding explains only that interval. September 22
occupied-period traffic produced Jev narrate/inspect approvals without text output.
Final review rejection and empty drafts leave no diagnostic record; do not infer
their cause from the activity flag. Home Assistant's last recorded delivery trace
completed September 21 at 23:55 UTC. See `docs/notification-delivery-investigation.md`.
Before the HA migration, camera failures included vision HTTP 500s and broker
disconnects for oversized base64-image packets; the old publication log was not an ACK.

Doctor Biz requested final review disabled temporarily. Commit `386b4af` deployed
`NARRATIVE_REVIEW_ENABLED=false` with a 60-second cooldown. Natural
door activity reached MQTT and completed Home Assistant speech/Slack actions at
2026-09-22 19:22:32 UTC. Set the switch true and restart to restore final review.

Camera analysis now uses HA `ha_entity_id` mappings, HOME_ASSISTANT_URL/TOKEN,
in-memory JPEG resize within 1280px, and Luna Chat Completions with low reasoning.
The configured proxy failed Responses even for text and failed full-size image
requests; the resized Chat request worked. Isolated real HA/vision/MQTT/Jev
validation delivered a 563-byte analysis-only event. Capture time is HA response
receipt time. Jev still independently decides whether camera evidence is useful.
Production runs camera migration commit `f777f9f`, retaining final review disabled.

Dashboard SSE must track sequence IDs, not deque length: the shared event buffer
stays at 100 once full. Qualify IDs with a process UUID to handle restart/reconnect.
The broad office subscription already covers cameras; adding the camera wildcard
delivers duplicate events with this broker. Camera rows consume analysis metadata,
not images. Dashboard history is in memory, with 100 shared events for replay;
each open table retains up to 100 rows. Never request captures on page load.

Transcript bundles use a separate collector normalizer, then existing SensorMessage
and Jev paths. Bundle time identifies a retrospective snapshot; utterance times
identify speech. Do not infer speaker identity from microphone name or treat a
spoken claim as a verified event. Both Jev assessment and final review receive
that context. See docs/transcript-ingestion.md for limits, mappings, and real checks.

Doctor Biz restored final narrative review on September 22 at 20:22 UTC because
notifications became noisy. Production NARRATIVE_REVIEW_ENABLED is true again;
retain it when deploying transcript ingestion. The cooldown remains 60 seconds.
