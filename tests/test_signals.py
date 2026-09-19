# ABOUTME: Validates office evidence, judgment, and signal envelope contracts
# ABOUTME: Ensures timestamps and JSON serialization preserve trusted facts

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from houseagent.signals import (
    EvidenceObservation,
    EvidenceWindow,
    Judgment,
    OfficeSignal,
    SignalLocation,
)


def test_evidence_window_serializes_aware_timestamps_in_json_mode():
    observed = EvidenceObservation(
        id="ev-1",
        sensor_id="door-1",
        sensor_type="contact",
        timestamp=datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc),
        value={"state": "open"},
        previous_value={"state": "closed"},
    )
    window = EvidenceWindow(
        site_id="hq",
        floor=2,
        zone_id="lobby",
        observed_at=observed.timestamp,
        observations=[observed],
    )

    payload = window.model_dump(mode="json")

    assert payload["observed_at"] == "2026-09-19T17:00:00Z"
    assert payload["observations"][0]["timestamp"] == "2026-09-19T17:00:00Z"
    assert payload["observations"][0]["previous_value"] == {"state": "closed"}


def test_evidence_rejects_naive_timestamps():
    with pytest.raises(ValidationError, match="timezone-aware"):
        EvidenceObservation(
            id="ev-1",
            sensor_id="door-1",
            sensor_type="contact",
            timestamp=datetime(2026, 9, 19, 17, 0),
            value={"state": "open"},
        )


def test_observation_signal_requires_matching_observations_and_evidence_ids():
    observation = EvidenceObservation(
        id="ev-1",
        sensor_id="door-1",
        sensor_type="contact",
        timestamp=datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc),
        value={"state": "open"},
    )
    signal = OfficeSignal(
        id="sig-1",
        kind="observation",
        emitted_at=datetime(2026, 9, 19, 17, 0, 1, tzinfo=timezone.utc),
        observed_at=observation.timestamp,
        location=SignalLocation(site_id="hq", floor=2, zone_id="lobby"),
        evidence_ids=[observation.id],
        observations=[observation],
    )

    assert signal.observations == [observation]

    with pytest.raises(ValidationError, match="match"):
        signal.model_copy(update={"evidence_ids": ["other"]}).model_validate(
            signal.model_copy(update={"evidence_ids": ["other"]}).model_dump()
        )
    for field, value in (
        (
            "judgment",
            Judgment(
                category="activity",
                significance="routine",
                narrate=False,
                confidence=0.9,
                model="jev-test",
            ),
        ),
        ("text", "not observation data"),
    ):
        with pytest.raises(ValidationError):
            OfficeSignal.model_validate({**signal.model_dump(), field: value})


def test_activity_signal_requires_judgment_and_evidence_without_prose():
    common = {
        "id": "sig-activity",
        "kind": "activity",
        "emitted_at": datetime(2026, 9, 19, 17, 0, 1, tzinfo=timezone.utc),
        "observed_at": datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc),
        "location": SignalLocation(site_id="hq", floor=2, zone_id="lobby"),
        "evidence_ids": ["ev-1"],
        "judgment": Judgment(
            category="activity",
            significance="notable",
            narrate=True,
            confidence=0.82,
            model="jev-test",
        ),
    }

    assert OfficeSignal(**common).judgment.category == "activity"
    with pytest.raises(ValidationError):
        OfficeSignal(**{**common, "judgment": None})
    with pytest.raises(ValidationError):
        OfficeSignal(**{**common, "evidence_ids": []})
    with pytest.raises(ValidationError):
        OfficeSignal(**{**common, "text": "contradictory prose"})
    with pytest.raises(ValidationError):
        OfficeSignal(
            **{
                **common,
                "observations": [
                    EvidenceObservation(
                        id="ev-1",
                        sensor_id="door-1",
                        sensor_type="contact",
                        timestamp=common["observed_at"],
                        value={"state": "open"},
                    )
                ],
            }
        )


def test_narrative_signal_requires_text_parent_and_evidence():
    common = {
        "id": "sig-narrative",
        "kind": "narrative",
        "emitted_at": datetime(2026, 9, 19, 17, 0, 1, tzinfo=timezone.utc),
        "observed_at": datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc),
        "location": SignalLocation(site_id="hq", floor=2, zone_id="lobby"),
        "evidence_ids": ["ev-1"],
        "text": "The door opened.",
        "parent_signal_id": "sig-activity",
    }

    assert OfficeSignal(**common).text == "The door opened."
    for field in ("text", "parent_signal_id", "evidence_ids"):
        with pytest.raises(ValidationError):
            OfficeSignal(**{**common, field: [] if field == "evidence_ids" else None})
    with pytest.raises(ValidationError):
        OfficeSignal(
            **{
                **common,
                "judgment": Judgment(
                    category="activity",
                    significance="routine",
                    narrate=True,
                    confidence=0.9,
                    model="jev-test",
                ),
            }
        )


def test_operational_signal_requires_known_error_code_and_forbids_content():
    common = {
        "id": "sig-operational",
        "kind": "operational",
        "emitted_at": datetime(2026, 9, 19, 17, 0, 1, tzinfo=timezone.utc),
        "observed_at": datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc),
        "location": SignalLocation(site_id="unknown", floor=0, zone_id="unknown"),
        "evidence_ids": [],
        "error_code": "judgment_failed",
    }

    assert OfficeSignal(**common).error_code == "judgment_failed"
    with pytest.raises(ValidationError):
        OfficeSignal(**{**common, "error_code": None})
    with pytest.raises(ValidationError):
        OfficeSignal(**{**common, "error_code": "database_exploded"})
    with pytest.raises(ValidationError):
        OfficeSignal(**{**common, "text": "raw failure text"})
    with pytest.raises(ValidationError):
        OfficeSignal(
            **{
                **common,
                "judgment": Judgment(
                    category="unknown",
                    significance="routine",
                    narrate=False,
                    confidence=0.5,
                    model="jev-test",
                ),
            }
        )


def test_non_operational_signals_forbid_error_codes():
    with pytest.raises(ValidationError):
        OfficeSignal(
            id="sig-1",
            kind="activity",
            emitted_at=datetime.now(timezone.utc),
            observed_at=datetime.now(timezone.utc),
            location=SignalLocation(site_id="hq", floor=1, zone_id="lobby"),
            evidence_ids=["ev-1"],
            judgment=Judgment(
                category="activity",
                significance="routine",
                narrate=False,
                confidence=0.9,
                model="jev-test",
            ),
            error_code="judgment_failed",
        )


def test_office_signal_rejects_raw_exception_objects():
    with pytest.raises(ValidationError):
        OfficeSignal(
            id="sig-1",
            kind="operational",
            emitted_at=datetime.now(timezone.utc),
            observed_at=datetime.now(timezone.utc),
            location=SignalLocation(site_id="hq", floor=1, zone_id="system"),
            evidence_ids=[],
            error_code=RuntimeError("secret transport detail"),
        )


def test_judgment_defaults_inspect_to_false_and_accepts_true():
    default = Judgment(
        category="activity",
        significance="notable",
        narrate=True,
        confidence=0.9,
        model="jev-test",
    )
    assert default.inspect is False

    explicit = Judgment(
        category="activity",
        significance="notable",
        narrate=True,
        inspect=True,
        confidence=0.9,
        model="jev-test",
    )
    assert explicit.inspect is True
