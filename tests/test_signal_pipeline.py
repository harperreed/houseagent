# ABOUTME: Exercises the evidence-first office signal and optional narrative pipeline
# ABOUTME: Verifies ordering, failure isolation, suppression, and recovery behavior

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from houseagent.agent_listener import AgentListener
from houseagent.house_bot import HouseBot
from houseagent.judgment import JudgmentError
from houseagent.signals import Judgment


NOW = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


class MQTTClient:
    def __init__(self):
        self.published = []

    def publish(self, topic, payload, qos=0):
        assert qos == 1
        self.published.append((topic, payload))
        return PublishReceipt()


class PublishReceipt:
    def __init__(self, *, published=True, rc=0):
        self.published = published
        self.rc = rc
        self.wait_timeouts = []

    def wait_for_publish(self, timeout):
        self.wait_timeouts.append(timeout)

    def is_published(self):
        return self.published


class Judge:
    def __init__(self, *, review=True):
        self.assess_calls = []
        self.review_calls = []
        self.review_result = review

    def assess(self, window, recent_signals):
        self.assess_calls.append((window, list(recent_signals)))
        return Judgment(
            category="activity",
            significance="notable",
            narrate=True,
            confidence=0.91,
            model="jev-test",
        )

    def review(self, window, text, recent_narratives):
        self.review_calls.append((window, text, list(recent_narratives)))
        return self.review_result


class Writer:
    def __init__(self, responses=("The door opened. Bold strategy.",)):
        self.responses = iter(responses)
        self.calls = []

    def generate_response(self, current_state, last_state, message_history=None):
        self.calls.append((current_state, last_state, message_history))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


def event(*, ts=NOW, sensor_id="door-1", zone_id="lobby", value="open"):
    return {
        "ts": ts.isoformat(),
        "sensor_id": sensor_id,
        "sensor_type": "contact",
        "zone_id": zone_id,
        "site_id": "hq",
        "floor": 2,
        "value": {"state": value},
    }


def send(listener, *messages):
    mqtt_message = SimpleNamespace(
        payload=json.dumps({"messages": list(messages)}).encode()
    )
    listener.on_message(listener.client, None, mqtt_message)


def signals(client):
    return [
        json.loads(payload)
        for topic, payload in client.published
        if topic == "houseevents/office/signals"
    ]


def listener(*, judge=None, writer=None, clock=None, cooldown=120):
    client = MQTTClient()
    return AgentListener(
        client,
        house_bot=writer or Writer(),
        judge=judge or Judge(),
        clock=clock or Clock(),
        narrative_cooldown_seconds=cooldown,
    )


def test_publishes_observation_then_activity_then_linked_narrative_and_text():
    pipeline = listener()

    send(pipeline, event())

    emitted = signals(pipeline.client)
    assert [item["kind"] for item in emitted] == [
        "observation",
        "activity",
        "narrative",
    ]
    assert emitted[0]["observations"][0]["value"] == {"state": "open"}
    assert emitted[1]["evidence_ids"] == emitted[0]["evidence_ids"]
    assert emitted[2]["parent_signal_id"] == emitted[1]["id"]
    assert emitted[2]["evidence_ids"] == emitted[0]["evidence_ids"]
    assert pipeline.client.published[-1] == (
        pipeline.notification_topic,
        "The door opened. Bold strategy.",
    )


def test_writer_failure_keeps_evidence_and_assessment_without_exception_text():
    pipeline = listener(writer=Writer((RuntimeError("secret credential"),)))

    send(pipeline, event())

    emitted = signals(pipeline.client)
    assert [item["kind"] for item in emitted] == [
        "observation",
        "activity",
        "operational",
    ]
    assert emitted[-1]["error_code"] == "narrative_failed"
    assert "secret" not in json.dumps(emitted)


def test_text_delivery_failure_emits_operational_signal_without_starting_cooldown():
    class TextFailingClient(MQTTClient):
        def publish(self, topic, payload, qos=0):
            self.published.append((topic, payload))
            return PublishReceipt(rc=4 if topic == "office/text" else 0)

    client = TextFailingClient()
    pipeline = AgentListener(
        client,
        house_bot=Writer(),
        judge=Judge(),
        clock=Clock(),
        narrative_cooldown_seconds=120,
    )
    pipeline.notification_topic = "office/text"

    send(pipeline, event())

    emitted = signals(client)
    assert emitted[-1]["kind"] == "operational"
    assert emitted[-1]["error_code"] == "publish_failed"
    assert pipeline.last_narrative_at is None


def test_jev_failure_fails_closed_after_publishing_evidence():
    class UnavailableJudge(Judge):
        def assess(self, window, recent_signals):
            raise JudgmentError("private upstream detail")

    writer = Writer()
    pipeline = listener(judge=UnavailableJudge(), writer=writer)

    send(pipeline, event())

    emitted = signals(pipeline.client)
    assert [item["kind"] for item in emitted] == ["observation", "operational"]
    assert emitted[-1]["error_code"] == "judgment_failed"
    assert not writer.calls
    assert "private" not in json.dumps(emitted)


def test_duplicate_event_is_silent_and_newer_unchanged_value_is_observation_only():
    judge = Judge()
    clock = Clock()
    pipeline = listener(judge=judge, clock=clock)
    first = event()

    send(pipeline, first)
    before_duplicate = len(pipeline.client.published)
    send(pipeline, first)
    clock.now += timedelta(seconds=10)
    send(pipeline, event(ts=clock.now))

    assert len(judge.assess_calls) == 1
    assert len(pipeline.client.published) == before_duplicate + 1
    assert signals(pipeline.client)[-1]["kind"] == "observation"


def test_global_cooldown_suppresses_only_narrative_work():
    clock = Clock()
    writer = Writer(("first", "after cooldown"))
    pipeline = listener(clock=clock, writer=writer)

    send(pipeline, event())
    clock.now += timedelta(seconds=30)
    send(pipeline, event(ts=clock.now, sensor_id="motion-1", value="active"))

    assert [item["kind"] for item in signals(pipeline.client)] == [
        "observation",
        "activity",
        "narrative",
        "observation",
        "activity",
    ]
    assert len(writer.calls) == 1

    clock.now += timedelta(seconds=91)
    send(pipeline, event(ts=clock.now, sensor_id="temp-1", value="warm"))
    assert len(writer.calls) == 2


def test_default_cooldown_spaces_narratives_by_twenty_minutes(monkeypatch):
    monkeypatch.delenv("NARRATIVE_COOLDOWN_SECONDS", raising=False)
    clock = Clock()
    writer = Writer(("first", "after cooldown"))
    client = MQTTClient()
    pipeline = AgentListener(
        client,
        house_bot=writer,
        judge=Judge(),
        clock=clock,
    )

    send(pipeline, event())
    clock.now += timedelta(seconds=1199)
    send(pipeline, event(ts=clock.now, sensor_id="motion-1", value="active"))
    assert len(writer.calls) == 1

    clock.now += timedelta(seconds=2)
    send(pipeline, event(ts=clock.now, sensor_id="temp-1", value="warm"))
    assert len(writer.calls) == 2


def test_configured_cooldown_overrides_default(monkeypatch):
    monkeypatch.setenv("NARRATIVE_COOLDOWN_SECONDS", "45")

    pipeline = AgentListener(
        MQTTClient(),
        house_bot=Writer(),
        judge=Judge(),
        clock=Clock(),
    )

    assert pipeline.narrative_cooldown == timedelta(seconds=45)


def test_rejected_draft_is_silent_and_does_not_start_cooldown():
    clock = Clock()
    judge = Judge(review=False)
    writer = Writer(("rejected", "accepted"))
    pipeline = listener(clock=clock, judge=judge, writer=writer)

    send(pipeline, event())
    judge.review_result = True
    clock.now += timedelta(seconds=1)
    send(pipeline, event(ts=clock.now, sensor_id="motion-1", value="active"))

    assert len(writer.calls) == 2
    assert [item["kind"] for item in signals(pipeline.client)].count("narrative") == 1
    assert [
        payload
        for topic, payload in pipeline.client.published
        if topic == pipeline.notification_topic
    ] == ["accepted"]


def test_review_disabled_publishes_draft_and_still_applies_cooldown(monkeypatch):
    monkeypatch.setenv("NARRATIVE_REVIEW_ENABLED", "false")
    clock = Clock()
    judge = Judge(review=False)
    writer = Writer(("first", "after cooldown"))
    pipeline = listener(clock=clock, judge=judge, writer=writer)

    send(pipeline, event())
    clock.now += timedelta(seconds=30)
    send(pipeline, event(ts=clock.now, sensor_id="motion-1", value="active"))

    assert len(judge.assess_calls) == 2
    assert judge.review_calls == []
    assert len(writer.calls) == 1
    assert [item["kind"] for item in signals(pipeline.client)] == [
        "observation",
        "activity",
        "narrative",
        "observation",
        "activity",
    ]
    assert pipeline.last_narrative_at == NOW
    assert [
        payload
        for topic, payload in pipeline.client.published
        if topic == pipeline.notification_topic
    ] == ["first"]


def test_review_disabled_still_obeys_jev_narrate_decision(monkeypatch):
    monkeypatch.setenv("NARRATIVE_REVIEW_ENABLED", "false")

    class QuietJudge(Judge):
        def assess(self, window, recent_signals):
            judgment = super().assess(window, recent_signals)
            return judgment.model_copy(update={"narrate": False})

    judge = QuietJudge()
    writer = Writer()
    pipeline = listener(judge=judge, writer=writer)

    send(pipeline, event())

    assert len(judge.assess_calls) == 1
    assert judge.review_calls == []
    assert writer.calls == []
    assert [item["kind"] for item in signals(pipeline.client)] == [
        "observation",
        "activity",
    ]


def test_review_enabled_rejects_draft_by_default(monkeypatch):
    monkeypatch.delenv("NARRATIVE_REVIEW_ENABLED", raising=False)
    judge = Judge(review=False)
    pipeline = listener(judge=judge)

    send(pipeline, event())

    assert len(judge.review_calls) == 1
    assert [item["kind"] for item in signals(pipeline.client)] == [
        "observation",
        "activity",
    ]
    assert pipeline.last_narrative_at is None


def test_review_setting_rejects_invalid_value(monkeypatch):
    monkeypatch.setenv("NARRATIVE_REVIEW_ENABLED", "sometimes")

    try:
        listener()
    except ValueError as error:
        assert "NARRATIVE_REVIEW_ENABLED" in str(error)
    else:
        raise AssertionError("invalid narrative review setting was accepted")


def test_review_outage_fails_closed_and_next_batch_recovers():
    class RecoveringJudge(Judge):
        def review(self, window, text, recent_narratives):
            if not self.review_calls:
                self.review_calls.append((window, text, list(recent_narratives)))
                raise JudgmentError("upstream response body")
            return True

    clock = Clock()
    pipeline = listener(
        clock=clock,
        judge=RecoveringJudge(),
        writer=Writer(("first", "second")),
    )

    send(pipeline, event())
    clock.now += timedelta(seconds=1)
    send(pipeline, event(ts=clock.now, sensor_id="motion-1", value="active"))

    emitted = signals(pipeline.client)
    assert [item.get("error_code") for item in emitted].count("review_failed") == 1
    assert emitted[-1]["kind"] == "narrative"
    assert "upstream response body" not in json.dumps(emitted)


def test_bad_sibling_does_not_discard_valid_event_or_cross_zones():
    judge = Judge(review=False)
    pipeline = listener(judge=judge)

    send(
        pipeline,
        event(zone_id="lobby"),
        {"sensor_id": "broken"},
        event(sensor_id="door-2", zone_id="lab"),
    )

    emitted = signals(pipeline.client)
    assert [item["kind"] for item in emitted].count("observation") == 2
    assert [item["kind"] for item in emitted].count("activity") == 2
    assert [item.get("error_code") for item in emitted].count("invalid_input") == 1
    assert {call[0].zone_id for call in judge.assess_calls} == {"lobby", "lab"}


def test_malformed_legacy_sibling_does_not_discard_valid_event():
    pipeline = listener(judge=Judge(review=False))

    send(
        pipeline,
        event(),
        {"entity_id": None, "attributes": ["not", "an", "object"]},
    )

    emitted = signals(pipeline.client)
    assert any(item["kind"] == "observation" for item in emitted)
    assert any(item.get("error_code") == "invalid_input" for item in emitted)


def test_configuration_bounds_are_validated(monkeypatch):
    monkeypatch.setenv("SITUATION_WINDOW_SECONDS", "0")

    try:
        AgentListener(MQTTClient(), house_bot=Writer(), judge=Judge())
    except ValueError as error:
        assert "SITUATION_WINDOW_SECONDS" in str(error)
    else:
        raise AssertionError("zero grouping window was accepted")


def test_missing_writer_prompt_does_not_prevent_observation(monkeypatch):
    monkeypatch.setenv("NARRATIVE_SYSTEM_PROMPT", "/missing/system-prompt")
    monkeypatch.setenv("NARRATIVE_HUMAN_PROMPT", "/missing/human-prompt")
    pipeline = listener(writer=HouseBot())

    send(pipeline, event())

    emitted = signals(pipeline.client)
    assert [item["kind"] for item in emitted] == [
        "observation",
        "activity",
        "operational",
    ]
    assert emitted[-1]["error_code"] == "narrative_failed"


def test_publish_waits_for_qos_ack_before_advancing_history():
    receipts = []

    class RecordingClient(MQTTClient):
        def publish(self, topic, payload, qos=0):
            self.published.append((topic, payload))
            receipt = PublishReceipt()
            receipts.append(receipt)
            return receipt

    client = RecordingClient()
    pipeline = AgentListener(client, house_bot=Writer(), judge=Judge(), clock=Clock())

    send(pipeline, event())

    assert receipts
    assert all(receipt.wait_timeouts == [5.0] for receipt in receipts)
    assert len(pipeline.recent_signals) == 1
    assert list(pipeline.recent_narratives) == ["The door opened. Bold strategy."]


def test_failed_observation_ack_does_not_abort_sibling_and_replay_has_no_previous():
    failed_once = False

    class SelectiveClient(MQTTClient):
        def publish(self, topic, payload, qos=0):
            nonlocal failed_once
            self.published.append((topic, payload))
            parsed = json.loads(payload) if topic.endswith("signals") else {}
            should_fail = (
                not failed_once
                and parsed.get("kind") == "observation"
                and parsed.get("location", {}).get("zone_id") == "a-fail"
            )
            if should_fail:
                failed_once = True
            return PublishReceipt(published=not should_fail)

    clock = Clock()
    client = SelectiveClient()
    pipeline = AgentListener(
        client,
        house_bot=Writer(),
        judge=Judge(review=False),
        clock=clock,
    )

    failed_event = event(zone_id="a-fail")
    send(pipeline, failed_event, event(sensor_id="door-2", zone_id="b-pass"))
    send(pipeline, failed_event)

    emitted = signals(client)
    successful_observations = [
        item for item in emitted if item["kind"] == "observation"
    ]
    assert any(
        item["location"]["zone_id"] == "b-pass" for item in successful_observations
    )
    replay = [
        item
        for item in successful_observations
        if item["location"]["zone_id"] == "a-fail"
    ][-1]
    attempts = [
        json.loads(payload)
        for topic, payload in client.published
        if topic.endswith("signals")
        and json.loads(payload).get("kind") == "observation"
        and json.loads(payload).get("location", {}).get("zone_id") == "a-fail"
    ]
    assert len(attempts) == 2
    assert replay["observations"][0]["previous_value"] is None


def test_signal_times_advance_and_cooldown_starts_after_text_ack():
    clock = Clock()

    class AdvancingReceipt(PublishReceipt):
        def wait_for_publish(self, timeout):
            super().wait_for_publish(timeout)
            clock.now += timedelta(seconds=1)

    class AdvancingClient(MQTTClient):
        def publish(self, topic, payload, qos=0):
            self.published.append((topic, payload))
            return AdvancingReceipt()

    client = AdvancingClient()
    pipeline = AgentListener(client, house_bot=Writer(), judge=Judge(), clock=clock)

    send(pipeline, event())

    emitted = signals(client)
    emitted_at = [
        datetime.fromisoformat(item["emitted_at"].replace("Z", "+00:00"))
        for item in emitted
    ]
    assert emitted_at == sorted(emitted_at)
    assert len(set(emitted_at)) == len(emitted_at)
    assert pipeline.last_narrative_at == clock.now
    assert pipeline.last_narrative_at > emitted_at[-1]


def test_legacy_messages_without_timestamps_use_one_received_at(monkeypatch):
    received_at = datetime(2026, 9, 19, 17, 0, tzinfo=timezone.utc)

    class LaterDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return received_at + timedelta(seconds=1)

    monkeypatch.setattr("houseagent.schemas.datetime", LaterDatetime)
    pipeline = listener(clock=lambda: received_at, judge=Judge(review=False))

    send(
        pipeline,
        {"sensor": "temperature", "room": "lab", "value": 22},
        {
            "entity_id": "binary_sensor.door",
            "area": "lobby",
            "to_state": "open",
        },
    )

    observations = [
        item for item in signals(pipeline.client) if item["kind"] == "observation"
    ]
    assert len(observations) == 2
    assert {item["observations"][0]["timestamp"] for item in observations} == {
        "2026-09-19T17:00:00Z"
    }
