# ABOUTME: Checks the live transcript scenario's evidence and failure assertions.
# ABOUTME: Rejects duplicate evidence and ungrounded or missing Jev activity.

import importlib.util
from pathlib import Path

import pytest


def validator():
    path = Path(__file__).parents[1] / "scripts/check_transcripts.py"
    assert path.exists(), "transcript validation script is missing"
    spec = importlib.util.spec_from_file_location("check_transcripts", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.validate_signals


def signals():
    return [
        {
            "kind": "observation",
            "location": {"zone_id": "test_lab"},
            "evidence_ids": ["evidence-1"],
            "observations": [
                {
                    "id": "evidence-1",
                    "sensor_type": "transcript",
                    "timestamp": "2026-09-22T12:00:00Z",
                    "value": {
                        "historical": True,
                        "utterances": [
                            {
                                "device": "validation-mic",
                                "text": "Exact text.",
                                "timestamp": "2026-09-22T12:00:00Z",
                            }
                        ],
                    },
                }
            ],
        },
        {
            "kind": "activity",
            "evidence_ids": ["evidence-1"],
            "judgment": {"model": "jev-1"},
        },
    ]


def test_accepts_exact_transcript_and_linked_jev_activity():
    assert validator()(signals(), {"Exact text.": "2026-09-22T12:00:00+00:00"}) == [
        "jev-1"
    ]


@pytest.mark.parametrize(
    "problem",
    ["duplicate", "timestamp", "text", "zone", "model", "evidence", "operational"],
)
def test_rejects_bad_transcript_pipeline_result(problem):
    received = signals()
    if problem == "duplicate":
        received.append(received[0])
    elif problem == "timestamp":
        received[0]["observations"][0]["value"]["utterances"][0]["timestamp"] = (
            "2026-09-22T12:01:00Z"
        )
    elif problem == "text":
        received[0]["observations"][0]["value"]["utterances"][0]["text"] = (
            "Changed text."
        )
    elif problem == "zone":
        received[0]["location"]["zone_id"] = "unknown"
    elif problem == "model":
        received[1]["judgment"]["model"] = "other"
    elif problem == "evidence":
        received[1]["evidence_ids"] = ["other"]
    else:
        received.append({"kind": "operational", "error_code": "invalid_input"})
    with pytest.raises(RuntimeError):
        validator()(received, {"Exact text.": "2026-09-22T12:00:00+00:00"})


def test_rejects_unexpected_utterance_inside_matching_observation():
    received = signals()
    received[0]["observations"][0]["value"]["utterances"].append(
        {
            "device": "validation-mic",
            "text": "UNEXPECTED EXTRA",
            "timestamp": "2026-09-22T12:00:00Z",
        }
    )
    with pytest.raises(RuntimeError, match="utterance_count"):
        validator()(received, {"Exact text.": "2026-09-22T12:00:00+00:00"})
