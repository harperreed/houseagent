# ABOUTME: Exercises office observation reduction, partitioning, and state bounds
# ABOUTME: Proves duplicate, stale, and cross-location evidence stays separate

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
import time

from houseagent.office_state import OfficeState
from houseagent.schemas import SensorMessage


NOW = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)


@contextmanager
def system_timezone(name: str):
    previous = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


def message(
    *,
    sensor_id: str = "door-1",
    sensor_type: str = "contact",
    zone_id: str = "lobby",
    site_id: str = "hq",
    floor: int = 1,
    timestamp: datetime = NOW,
    value: dict | None = None,
) -> SensorMessage:
    return SensorMessage(
        ts=timestamp.isoformat(),
        sensor_id=sensor_id,
        sensor_type=sensor_type,
        zone_id=zone_id,
        site_id=site_id,
        floor=floor,
        value=value or {"state": "open"},
    )


def test_empty_input_emits_no_windows():
    assert OfficeState().observe([], NOW) == []


def test_observations_are_partitioned_by_site_floor_and_zone():
    messages = [
        message(sensor_id="a", site_id="north", floor=1, zone_id="unknown"),
        message(sensor_id="b", site_id="south", floor=1, zone_id="unknown"),
        message(sensor_id="c", site_id="north", floor=2, zone_id="unknown"),
        message(sensor_id="d", site_id="north", floor=1, zone_id="lobby"),
    ]

    windows = OfficeState().observe(messages, NOW)

    assert [
        (window.site_id, window.floor, window.zone_id, len(window.observations))
        for window in windows
    ] == [
        ("north", 1, "lobby", 1),
        ("north", 1, "unknown", 1),
        ("north", 2, "unknown", 1),
        ("south", 1, "unknown", 1),
    ]


def test_unknown_zone_does_not_group_unrelated_sensors():
    windows = OfficeState().observe(
        [
            message(sensor_id="door", zone_id="unknown"),
            message(sensor_id="thermostat", zone_id="unknown"),
        ],
        NOW,
    )

    assert [[item.sensor_id for item in window.observations] for window in windows] == [
        ["door"],
        ["thermostat"],
    ]


def test_event_time_grouping_never_exceeds_window_from_first_event():
    state = OfficeState(grouping_window=timedelta(seconds=60))
    messages = [
        message(sensor_id="a", timestamp=NOW - timedelta(seconds=120)),
        message(sensor_id="b", timestamp=NOW - timedelta(seconds=61)),
        message(sensor_id="c", timestamp=NOW - timedelta(seconds=59)),
        message(sensor_id="d", timestamp=NOW),
    ]

    windows = state.observe(messages, NOW)

    assert [[item.sensor_id for item in window.observations] for window in windows] == [
        ["a", "b"],
        ["c", "d"],
    ]
    assert windows[0].observed_at == NOW - timedelta(seconds=61)
    assert windows[1].observed_at == NOW


def test_duplicate_stale_and_out_of_order_observations_are_suppressed():
    state = OfficeState(freshness=timedelta(minutes=5))
    current = message(timestamp=NOW - timedelta(seconds=30))

    first = state.observe([current, current], NOW)
    duplicate = state.observe([current], NOW)
    stale = state.observe(
        [message(sensor_id="stale", timestamp=NOW - timedelta(minutes=6))], NOW
    )
    out_of_order = state.observe(
        [message(timestamp=NOW - timedelta(seconds=45), value={"state": "closed"})],
        NOW,
    )

    assert len(first) == 1
    assert len(first[0].observations) == 1
    assert duplicate == []
    assert stale == []
    assert out_of_order == []


def test_naive_legacy_timestamp_uses_system_timezone_and_remains_fresh():
    with system_timezone("America/Chicago"):
        legacy = SensorMessage.from_legacy(
            {
                "entity_id": "binary_sensor.door",
                "from_state": "off",
                "to_state": "on",
                "area": "lobby",
                "timestamp": "2026-09-19T12:00:00",
            },
            {"lobby": "lobby"},
        )
        windows = OfficeState().observe([legacy], NOW)

    assert legacy.ts == "2026-09-19T17:00:00+00:00"
    assert windows[0].observations[0].timestamp == NOW


def test_generated_legacy_timestamp_is_aware_utc_and_immediately_fresh():
    with system_timezone("America/Chicago"):
        legacy = SensorMessage.from_legacy(
            {"sensor": "temperature", "value": 22, "room": "lobby"},
            {"lobby": "lobby"},
        )
        timestamp = datetime.fromisoformat(legacy.ts)
        windows = OfficeState().observe(
            [legacy], datetime.now(timezone.utc) + timedelta(seconds=1)
        )

    assert timestamp.utcoffset() == timedelta(0)
    assert len(windows) == 1


def test_previous_value_is_scoped_to_sensor_location_and_first_state_is_unknown():
    state = OfficeState()
    initial = state.observe([message(value={"state": "closed"})], NOW)
    changed = state.observe(
        [message(timestamp=NOW + timedelta(seconds=10), value={"state": "open"})],
        NOW + timedelta(seconds=10),
    )
    other_site = state.observe(
        [
            message(
                site_id="branch",
                timestamp=NOW + timedelta(seconds=20),
                value={"state": "open"},
            )
        ],
        NOW + timedelta(seconds=20),
    )

    assert initial[0].observations[0].previous_value is None
    assert changed[0].observations[0].previous_value == {"state": "closed"}
    assert other_site[0].observations[0].previous_value is None


def test_evidence_ids_are_stable_and_image_blobs_are_excluded():
    observation = message(
        value={
            "state": "occupied",
            "image": "very-large-base64-data",
            "attributes": {"image_base64": "also-large", "temperature": 22},
        }
    )

    first = OfficeState().observe([observation], NOW)[0].observations[0]
    second = OfficeState().observe([observation], NOW)[0].observations[0]

    assert first.id == second.id
    assert first.id.startswith("ev_")
    assert first.value == {"state": "occupied", "attributes": {"temperature": 22}}


def test_state_is_pruned_and_bounded():
    state = OfficeState(max_state_entries=2, max_seen_entries=2)
    state.observe(
        [
            message(sensor_id="a", timestamp=NOW - timedelta(seconds=2)),
            message(sensor_id="b", timestamp=NOW - timedelta(seconds=1)),
            message(sensor_id="c", timestamp=NOW),
        ],
        NOW,
    )

    revisited = state.observe(
        [message(sensor_id="a", timestamp=NOW + timedelta(seconds=1))],
        NOW + timedelta(seconds=1),
    )

    assert revisited[0].observations[0].previous_value is None
