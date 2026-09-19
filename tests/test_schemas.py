# ABOUTME: Tests for Pydantic schema models validating sensor messages
# ABOUTME: Covers SensorMessage, LegacyMessage, and format conversions

import json
from pathlib import Path

import pytest
from houseagent.schemas import SensorMessage, LegacyMessage


FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("field", ["sensor_id", "sensor_type", "zone_id", "site_id"])
@pytest.mark.parametrize("empty", ["", "   "])
def test_sensor_identity_cannot_be_blank(field, empty):
    data = dict(
        ts="2026-09-19T12:00:00Z",
        sensor_id="temperature",
        sensor_type="temperature",
        zone_id="lab",
        site_id="hq",
        value={"celsius": 22},
    )
    data[field] = empty
    with pytest.raises(ValueError):
        SensorMessage.model_validate(data)


def test_home_assistant_null_attributes_are_empty():
    sensor = SensorMessage.from_legacy(
        {"entity_id": "sensor.temperature", "to_state": "22", "attributes": None}, {}
    )
    assert sensor.value["attributes"] == {}


def test_sensor_message_valid():
    """Test SensorMessage accepts valid office sensor data"""
    msg = SensorMessage(
        ts="2025-10-14T10:30:00Z",
        sensor_id="temp_01",
        sensor_type="temperature",
        zone_id="conf_room_a",
        site_id="hq",
        floor=1,
        value={"celsius": 22.5},
    )
    assert msg.sensor_id == "temp_01"
    assert msg.value["celsius"] == 22.5


def test_sensor_message_requires_fields():
    """Test SensorMessage rejects missing required fields"""
    with pytest.raises(ValueError):
        SensorMessage(
            sensor_id="temp_01",
            sensor_type="temperature",
            # Missing required fields
        )


def test_legacy_message_format():
    """Test LegacyMessage supports old home automation format"""
    msg = LegacyMessage(sensor="motion_sensor", value=True, room="living_room")
    assert msg.sensor == "motion_sensor"
    assert msg.room == "living_room"


def test_legacy_to_sensor_conversion():
    """Test converting legacy format to new SensorMessage"""
    legacy = {"sensor": "temp_hall", "value": 21.0, "room": "hallway"}
    zone_map = {"hallway": "zone_hall"}

    msg = SensorMessage.from_legacy(legacy, zone_map)
    assert msg.sensor_id == "temp_hall"
    assert msg.zone_id == "zone_hall"
    assert msg.value["reading"] == 21.0


def test_home_assistant_format():
    """Test LegacyMessage supports Home Assistant format"""
    msg = LegacyMessage(
        entity_id="binary_sensor.speaking_detected",
        from_state="off",
        to_state="on",
        area="main_office",
        timestamp="2025-10-14T14:49:00.989588-05:00",
        attributes={"device_class": "occupancy", "friendly_name": "Speaking Detected"},
    )
    assert msg.entity_id == "binary_sensor.speaking_detected"
    assert msg.area == "main_office"
    assert msg.to_state == "on"


def test_home_assistant_string_attributes_are_preserved_as_source_text():
    payload = json.loads(
        (FIXTURES / "legacy_home_assistant_string_attributes.json").read_text()
    )

    legacy = LegacyMessage.model_validate(payload)
    msg = SensorMessage.from_legacy(legacy.model_dump(exclude_none=True), {})

    assert legacy.attributes == {"source_text": payload["attributes"]}
    assert msg.value["attributes"] == {"source_text": payload["attributes"]}
    assert msg.zone_id == "unknown"


@pytest.mark.parametrize("area", [None, "", "   ", "None", "unknown"])
def test_home_assistant_unknown_area_sentinels_use_unknown_zone(area):
    msg = SensorMessage.from_legacy(
        {"entity_id": "binary_sensor.person", "area": area},
        {"main_office": "office_main"},
    )

    assert msg.zone_id == "unknown"


def test_home_assistant_real_area_still_uses_zone_map():
    msg = SensorMessage.from_legacy(
        {"entity_id": "binary_sensor.person", "area": "main_office"},
        {"main_office": "office_main"},
    )

    assert msg.zone_id == "office_main"


def test_home_assistant_lowercase_none_area_remains_a_real_zone():
    msg = SensorMessage.from_legacy(
        {"entity_id": "binary_sensor.person", "area": "none"},
        {},
    )

    assert msg.zone_id == "none"


@pytest.mark.parametrize(
    ("room", "expected_zone"),
    [("None", "unknown"), ("none", "none")],
)
def test_old_legacy_room_distinguishes_unknown_sentinel(room, expected_zone):
    msg = SensorMessage.from_legacy(
        {"sensor": "motion", "room": room},
        {},
    )

    assert msg.zone_id == expected_zone


def test_home_assistant_to_sensor_conversion():
    """Test converting Home Assistant format to SensorMessage"""
    ha_msg = {
        "entity_id": "binary_sensor.speaking_detected",
        "from_state": "off",
        "to_state": "on",
        "area": "main_office",
        "timestamp": "2025-10-14T14:49:00.989588-05:00",
        "attributes": {
            "device_class": "occupancy",
            "friendly_name": "Speaking Detected",
        },
    }
    zone_map = {"main_office": "office_main"}

    msg = SensorMessage.from_legacy(ha_msg, zone_map)
    assert msg.sensor_id == "binary_sensor.speaking_detected"
    assert msg.sensor_type == "speaking"
    assert msg.zone_id == "office_main"
    assert msg.ts == "2025-10-14T14:49:00.989588-05:00"
    assert msg.value["state"] == "on"
    assert msg.value["previous_state"] == "off"
    assert msg.value["attributes"]["device_class"] == "occupancy"


def test_camera_style_entity_uses_state_when_to_state_is_absent():
    camera_event = {
        "entity_id": "camera.front_entrance",
        "state": "captured",
        "area": "entryway",
        "timestamp": "2026-09-19T17:00:00Z",
        "attributes": {"camera_id": "front_entrance"},
    }

    msg = SensorMessage.from_legacy(camera_event, {"entryway": "entryway"})

    assert msg.zone_id == "entryway"
    assert msg.value["state"] == "captured"


def test_legacy_message_preserves_optional_site_and_floor():
    payload = {
        "entity_id": "camera.loading_dock",
        "state": "captured",
        "area": "dock",
        "site_id": "warehouse",
        "floor": 3,
    }

    legacy = LegacyMessage.model_validate(payload)
    msg = SensorMessage.from_legacy(
        legacy.model_dump(exclude_none=True) | {"state": payload["state"]},
        {},
        default_timestamp="2026-09-19T17:00:00Z",
    )

    assert msg.site_id == "warehouse"
    assert msg.floor == 3
    assert msg.zone_id == "dock"


def test_strip_none_string_from_attributes():
    """Test that attributes with string 'None' values are stripped"""
    ha_msg = {
        "entity_id": "media_player.living_room",
        "from_state": "idle",
        "to_state": "playing",
        "area": "living_room",
        "timestamp": "2025-10-14T14:49:00.989588-05:00",
        "attributes": {
            "media_title": "Some Song",
            "artist": "None",
            "album": "None",
            "friendly_name": "Living Room Speaker",
        },
    }
    zone_map = {"living_room": "zone_living"}

    msg = SensorMessage.from_legacy(ha_msg, zone_map)
    assert "media_title" in msg.value["attributes"]
    assert "friendly_name" in msg.value["attributes"]
    assert "artist" not in msg.value["attributes"]
    assert "album" not in msg.value["attributes"]


def test_strip_null_from_attributes():
    """Test that attributes with None (null) values are stripped"""
    ha_msg = {
        "entity_id": "media_player.living_room",
        "from_state": "idle",
        "to_state": "playing",
        "area": "living_room",
        "timestamp": "2025-10-14T14:49:00.989588-05:00",
        "attributes": {
            "media_title": "Some Song",
            "artist": None,
            "album_art": None,
            "friendly_name": "Living Room Speaker",
        },
    }
    zone_map = {"living_room": "zone_living"}

    msg = SensorMessage.from_legacy(ha_msg, zone_map)
    assert "media_title" in msg.value["attributes"]
    assert "friendly_name" in msg.value["attributes"]
    assert "artist" not in msg.value["attributes"]
    assert "album_art" not in msg.value["attributes"]


def test_preserves_falsy_but_valid_attributes():
    """Test that falsy but meaningful values like 0, False, empty string are kept"""
    ha_msg = {
        "entity_id": "sensor.thermostat",
        "from_state": "off",
        "to_state": "on",
        "area": "main_office",
        "timestamp": "2025-10-14T14:49:00.989588-05:00",
        "attributes": {
            "temperature": 0,
            "is_active": False,
            "label": "",
            "brightness": None,
            "source": "None",
        },
    }
    zone_map = {"main_office": "office_main"}

    msg = SensorMessage.from_legacy(ha_msg, zone_map)
    attrs = msg.value["attributes"]
    assert attrs["temperature"] == 0
    assert attrs["is_active"] is False
    assert attrs["label"] == ""
    assert "brightness" not in attrs
    assert "source" not in attrs
