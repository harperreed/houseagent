# ABOUTME: Verifies live-check validation accepts narratives from any activity
# ABOUTME: Guards late operational failures after the first assessed signal

import importlib.util
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location(
    "check_live", Path(__file__).parents[1] / "scripts/check_live.py"
)
assert spec and spec.loader
check_live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_live)


def test_live_validation_correlates_each_narrative_to_any_activity():
    received = [
        {"kind": "activity", "id": "activity-1"},
        {"kind": "activity", "id": "activity-2"},
        {
            "kind": "narrative",
            "parent_signal_id": "activity-2",
            "text": "Probe narrative.",
        },
    ]

    check_live.validate_completed_signals(received, ["Probe narrative."])


def test_live_validation_rejects_late_operational_failure():
    received = [
        {"kind": "activity", "id": "activity-1"},
        {"kind": "operational", "error_code": "review_failed"},
    ]

    with pytest.raises(RuntimeError, match="operational"):
        check_live.validate_completed_signals(received, [])
