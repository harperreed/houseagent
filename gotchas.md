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
