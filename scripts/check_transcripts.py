# ABOUTME: Exercises raw transcript bundles through the real collector and agent.
# ABOUTME: Checks exact evidence, Jev linkage, and deduplication on loopback MQTT.

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Condition, Event
import time
from uuid import uuid4

from dotenv import dotenv_values
import paho.mqtt.client as mqtt


def validate_signals(received: list[dict], expected: dict[str, str]) -> list[str]:
    """Require each input once, preserving event time and linked real judgment."""
    if any(signal["kind"] == "operational" for signal in received):
        raise RuntimeError("operational_signal_received")
    observations = [
        (signal, observation)
        for signal in received
        if signal["kind"] == "observation"
        for observation in signal["observations"]
    ]
    if len(observations) != len(expected):
        raise RuntimeError("unexpected_observation_count")
    utterances = [
        (signal, observation, utterance)
        for signal, observation in observations
        for utterance in observation["value"].get("utterances", [])
    ]
    if len(utterances) != len(expected):
        raise RuntimeError("unexpected_utterance_count")
    models = set()
    for text, timestamp in expected.items():
        matches = [
            (signal, observation, utterance)
            for signal, observation, utterance in utterances
            if observation["sensor_type"] == "transcript"
            and utterance.get("text") == text
        ]
        if len(matches) != 1:
            raise RuntimeError("transcript_missing_or_duplicated")
        signal, observation, utterance = matches[0]
        if (
            datetime.fromisoformat(utterance["timestamp"])
            != datetime.fromisoformat(timestamp)
            or signal["location"]["zone_id"] != "test_lab"
            or observation["value"].get("historical") is not True
            or utterance.get("device") != "validation-mic"
        ):
            raise RuntimeError("transcript_timestamp_or_location_changed")
        activities = [
            activity
            for activity in received
            if activity["kind"] == "activity"
            and observation["id"] in activity["evidence_ids"]
        ]
        if len(activities) != 1 or not activities[0]["judgment"]["model"].startswith(
            "jev-"
        ):
            raise RuntimeError("missing_unique_jev_activity")
        models.add(activities[0]["judgment"]["model"])
    return sorted(models)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run real collector, agent and Jev APIs on disposable loopback MQTT."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".scratch/transcript-results.json"),
        help="result JSON; bounded-run provider logs are saved beside it",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="maximum seconds to wait for each pipeline stage (default: 120)",
    )
    args = parser.parse_args()
    if args.timeout < 1:
        parser.error("--timeout must be positive")
    dotenv = dotenv_values(".env")
    # Blank dotenv keys so child load_dotenv cannot reintroduce production settings.
    env = {key: "" for key in dotenv}
    for key in ("PATH", "HOME", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR"):
        if key in os.environ:
            env[key] = os.environ[key]
    for key in (
        "TYPESAFE_API_KEY",
        "TYPESAFE_BASE_URL",
        "TYPESAFE_DEFAULT_MODEL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_ORG_ID",
        "OPENAI_PROJECT_ID",
        "NARRATIVE_MODEL",
    ):
        value = os.environ.get(key) or dotenv.get(key)
        if value:
            env[key] = value
    if not shutil.which("mosquitto") or any(
        not env.get(key) for key in ("TYPESAFE_API_KEY", "OPENAI_API_KEY")
    ):
        parser.error("Requires mosquitto and TYPESAFE_API_KEY / OPENAI_API_KEY")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    log_path = args.output.with_suffix(".log")
    received = []
    condition = Condition()
    subscribed = Event()
    prefix = f"validation/{uuid4().hex}"
    topics = {
        "SUBSCRIBE_TOPIC": f"{prefix}/input",
        "MESSAGE_BUNDLE_TOPIC": f"{prefix}/bundle",
        "SIGNAL_TOPIC": f"{prefix}/signals",
        "NOTIFICATION_TOPIC": f"{prefix}/narrative",
    }
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id=f"check-{uuid4().hex}"
    )

    def on_connect(client, userdata, flags, reason_code, properties):
        client.subscribe(topics["SIGNAL_TOPIC"], qos=1)

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        subscribed.set()

    def on_message(client, userdata, message):
        with condition:
            received.append(json.loads(message.payload))
            condition.notify_all()

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    processes = []

    def wait_for(predicate, failure):
        deadline = time.monotonic() + args.timeout
        with condition:
            while not predicate():
                if any(process.poll() is not None for process in processes):
                    raise RuntimeError("subprocess_exited")
                if time.monotonic() >= deadline:
                    raise RuntimeError(failure)
                condition.wait(0.1)

    def publish(bundle, retain=False):
        result = client.publish(
            topics["SUBSCRIBE_TOPIC"], json.dumps(bundle), qos=1, retain=retain
        )
        result.wait_for_publish(5)
        if not result.is_published():
            raise RuntimeError("input_publish_timeout")

    with (
        TemporaryDirectory(prefix="houseagent-transcripts-") as temp,
        log_path.open("w") as log,
    ):
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            broker_config = Path(temp) / "mosquitto.conf"
            broker_config.write_text(
                f"listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n"
            )
            floor_plan = Path(temp) / "floor_plan.json"
            floor_plan.write_text(
                json.dumps({"zones": {"test_lab": {"floor": 1}}, "cameras": []})
            )
            agent_id = f"validation-agent-{uuid4().hex}"
            env.update(
                topics
                | {
                    "MQTT_BROKER_ADDRESS": "127.0.0.1",
                    "MQTT_PORT": str(port),
                    "MQTT_USERNAME": "",
                    "MQTT_PASSWORD": "",
                    "MQTT_KEEP_ALIVE_INTERVAL": "60",
                    "MQTT_AGENT_CLIENT_ID": agent_id,
                    "MQTT_COLLECTOR_CLIENT_ID": f"validation-collector-{uuid4().hex}",
                    "TIMEOUT": "1",
                    "DEBUG": "",
                    "ZONE_MAP": json.dumps({"validation-mic": "test_lab"}),
                    "FLOOR_PLAN_PATH": str(floor_plan),
                    "MAX_QUEUE_SIZE": "100",
                    "NARRATIVE_COOLDOWN_SECONDS": "1200",
                    "NARRATIVE_REVIEW_ENABLED": "true",
                    "NARRATIVE_SYSTEM_PROMPT": "prompts/housebot_system.txt",
                    "NARRATIVE_HUMAN_PROMPT": "prompts/housebot_human.txt",
                }
            )
            broker = subprocess.Popen(
                ["mosquitto", "-c", str(broker_config), "-v"], stdout=log, stderr=log
            )
            processes.append(broker)

            def broker_ready():
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        return True
                except OSError:
                    return False

            wait_for(broker_ready, "broker_start_timeout")
            client.connect("127.0.0.1", port)
            client.loop_start()
            if not subscribed.wait(5):
                raise RuntimeError("subscriber_not_ready")
            agent = subprocess.Popen(
                [sys.executable, "agent.py"], env=env, stdout=log, stderr=log
            )
            processes.append(agent)
            wait_for(
                lambda: f"Sending SUBACK to {agent_id}" in log_path.read_text(),
                "agent_subscribe_timeout",
            )
            collector = subprocess.Popen(
                [sys.executable, "collector.py"], env=env, stdout=log, stderr=log
            )
            processes.append(collector)
            now = datetime.now(timezone.utc)
            first = {
                "device": "validation-mic",
                "text": "The meeting room projector is flickering again.",
                "timestamp": (now - timedelta(minutes=1)).isoformat(),
            }
            second = {
                "device": "validation-mic",
                "text": f"Validation transcript probe {uuid4().hex}.",
                "timestamp": now.isoformat(),
            }
            bundle = {
                "type": "raw_transcript_bundle",
                "generated_at": now.isoformat(),
                "window": "15min",
                "messages": [first],
            }
            publish(bundle, retain=True)
            wait_for(
                lambda: any(s["kind"] in ("activity", "operational") for s in received),
                "first_activity_timeout",
            )
            validate_signals(received, {first["text"]: first["timestamp"]})
            publish(bundle)
            publish(
                bundle
                | {
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "messages": [first, second],
                }
            )

            def probe_assessed():
                if any(s["kind"] == "operational" for s in received):
                    return True
                ids = {
                    o["id"]
                    for s in received
                    for o in s.get("observations", [])
                    if any(
                        u.get("text") == second["text"]
                        for u in o["value"].get("utterances", [])
                    )
                }
                return any(
                    ids.intersection(s["evidence_ids"])
                    for s in received
                    if s["kind"] == "activity"
                )

            wait_for(probe_assessed, "probe_activity_timeout")
            # All inputs precede the probe. Graceful agent shutdown drains optional narrative work.
            collector.terminate()
            collector.wait(timeout=10)
            agent.terminate()
            agent.wait(timeout=args.timeout)
            client.disconnect()
            client.loop_stop()
            models = validate_signals(
                received, {m["text"]: m["timestamp"] for m in (first, second)}
            )
            result = {
                "passed": True,
                "signals": received,
                "jev_models": models,
                "duplicate_suppressed": True,
            }
            args.output.write_text(json.dumps(result, indent=2) + "\n")
            counts = {
                kind: sum(s["kind"] == kind for s in received)
                for kind in ("observation", "activity", "narrative", "operational")
            }
            print(
                f"Transcript check passed: {json.dumps(counts)}; Jev: {', '.join(models)}"
            )
            print(f"Evidence: {args.output}; logs: {log_path}")
            return 0
        except Exception as error:
            args.output.write_text(
                json.dumps(
                    {
                        "passed": False,
                        "error_type": type(error).__name__,
                        "error": str(error),
                        "signals": received,
                    },
                    indent=2,
                )
                + "\n"
            )
            print(
                f"Transcript check failed ({type(error).__name__}); inspect {args.output} and {log_path}",
                file=sys.stderr,
            )
            return 1
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
            client.disconnect()
            client.loop_stop()


if __name__ == "__main__":
    raise SystemExit(main())
