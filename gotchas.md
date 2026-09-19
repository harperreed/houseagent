# Project notes

The intended product is office signals; narrative is one optional signal. Doctor
Biz wants Jev to own decisions and judgment, and favors small changes over a
rewrite. See `docs/office-signals-audit.md` for the initial audit and proposal.

The locked ONNX Runtime dependency does not install on Python 3.14. The audit
baseline passed with `uv run --python 3.13 --locked pytest -q` (138 tests).
The existing camera test named end-to-end mocks capture and MQTT; passing it is
not evidence of live operation.
