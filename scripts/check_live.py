# ABOUTME: Exercises the office agent through an isolated real MQTT broker.
# ABOUTME: Records live Jev and writer evidence without using production topics.

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from threading import Condition, Event
import time
from uuid import uuid4

from dotenv import load_dotenv
import paho.mqtt.client as mqtt


def validate_completed_signals(received: list[dict], narratives: list[str]) -> None:
    """Validate failures and narrative linkage after the worker has drained."""
    if any(signal["kind"] == "operational" for signal in received):
        raise RuntimeError("agent_emitted_operational_failure")
    activity_ids = {signal["id"] for signal in received if signal["kind"] == "activity"}
    for narrative in (signal for signal in received if signal["kind"] == "narrative"):
        assert narrative["parent_signal_id"] in activity_ids
        assert narrative["text"] in narratives


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__
        or "Check real MQTT, Jev, and narrative APIs on isolated local topics."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".scratch/live-results.json"),
        help="result JSON; provider logs are saved beside it",
    )
    args = parser.parse_args()
    load_dotenv(".env")
    missing = [
        key for key in ("TYPESAFE_API_KEY", "OPENAI_API_KEY") if not os.getenv(key)
    ]
    if missing or not shutil.which("mosquitto"):
        parser.error(
            "Requires mosquitto and both TYPESAFE_API_KEY and OPENAI_API_KEY in .env"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with socket.socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        port = port_probe.getsockname()[1]
    prefix = f"validation/{uuid4().hex}"
    topics = {
        "MESSAGE_BUNDLE_TOPIC": f"{prefix}/bundle",
        "SIGNAL_TOPIC": f"{prefix}/signals",
        "NOTIFICATION_TOPIC": f"{prefix}/narrative",
    }
    received = []
    narratives = []
    condition = Condition()
    subscribed = Event()

    def on_connect(client, userdata, flags, reason_code, properties):
        client.subscribe(f"{prefix}/#", qos=1)

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        subscribed.set()

    def on_message(client, userdata, msg):
        if msg.topic == topics["SIGNAL_TOPIC"]:
            with condition:
                received.append(json.loads(msg.payload))
                condition.notify_all()
        elif msg.topic == topics["NOTIFICATION_TOPIC"]:
            with condition:
                narratives.append(msg.payload.decode())
                condition.notify_all()

    broker = agent = None
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2, client_id=f"check-{uuid4().hex[:8]}"
    )
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    log_path = args.output.with_suffix(".log")
    with log_path.open("w") as log:
        try:
            broker = subprocess.Popen(
                ["mosquitto", "-p", str(port)], stdout=log, stderr=log
            )
            deadline = time.monotonic() + 10
            while True:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    if time.monotonic() > deadline or broker.poll() is not None:
                        raise RuntimeError("isolated_broker_start_failed")
                    time.sleep(0.05)
            client.connect("127.0.0.1", port)
            client.loop_start()
            if not subscribed.wait(5):
                raise RuntimeError("test_subscriber_not_ready")
            env = (
                os.environ
                | topics
                | {
                    "MQTT_BROKER_ADDRESS": "127.0.0.1",
                    "MQTT_PORT": str(port),
                    "MQTT_USERNAME": "",
                    "MQTT_PASSWORD": "",
                    "MQTT_AGENT_CLIENT_ID": f"validation-{uuid4().hex[:8]}",
                }
            )
            agent = subprocess.Popen(
                [sys.executable, "agent.py"], env=env, stdout=log, stderr=log
            )
            # Retained test input closes the startup subscription race on this disposable broker.
            now = datetime.now(timezone.utc).isoformat()
            batch = {
                "messages": [
                    {
                        "ts": now,
                        "site_id": "validation",
                        "floor": 1,
                        "zone_id": "test_lab",
                        "sensor_id": "temperature",
                        "sensor_type": "temperature",
                        "value": {"celsius": 38.5},
                    },
                    {
                        "ts": now,
                        "site_id": "validation",
                        "floor": 1,
                        "zone_id": "test_lab",
                        "sensor_id": "co2",
                        "sensor_type": "air_quality",
                        "value": {"co2_ppm": 2200},
                    },
                ]
            }
            payload = json.dumps(batch)
            client.publish(
                topics["MESSAGE_BUNDLE_TOPIC"], payload, qos=1, retain=True
            ).wait_for_publish(5)
            with condition:
                completed = condition.wait_for(
                    lambda: any(
                        s["kind"] in ("activity", "operational") for s in received
                    ),
                    timeout=60,
                )
            if not completed:
                raise RuntimeError("no_assessed_signal_received")
            if any(s["kind"] == "operational" for s in received):
                raise RuntimeError("agent_emitted_operational_failure")
            assert received[0]["kind"] == "observation"
            activity = next(s for s in received if s["kind"] == "activity")
            assert activity["judgment"]["model"].startswith("jev-")
            assert set(activity["evidence_ids"]) == set(received[0]["evidence_ids"])
            # Duplicate sensor identities/timestamps/values must not create another observation.
            client.publish(
                topics["MESSAGE_BUNDLE_TOPIC"], payload, qos=1
            ).wait_for_publish(5)
            probe = {
                "messages": [
                    {
                        "ts": datetime.now(timezone.utc).isoformat(),
                        "site_id": "validation",
                        "floor": 1,
                        "zone_id": "test_lab",
                        "sensor_id": "queue_probe",
                        "sensor_type": "temperature",
                        "value": {"celsius": 22.0},
                    }
                ]
            }
            client.publish(
                topics["MESSAGE_BUNDLE_TOPIC"], json.dumps(probe), qos=1
            ).wait_for_publish(5)
            with condition:
                drained = condition.wait_for(
                    lambda: any(
                        any(
                            o["sensor_id"] == "queue_probe"
                            for o in s.get("observations", [])
                        )
                        for s in received
                    ),
                    timeout=60,
                )
            assert drained, "worker did not process the queue probe"
            probe_observation = next(
                signal
                for signal in received
                if signal["kind"] == "observation"
                and any(
                    observation["sensor_id"] == "queue_probe"
                    for observation in signal["observations"]
                )
            )
            barrier = {
                "messages": [
                    {
                        **probe["messages"][0],
                        "ts": datetime.now(timezone.utc).isoformat(),
                    }
                ]
            }
            client.publish(
                topics["MESSAGE_BUNDLE_TOPIC"], json.dumps(barrier), qos=1
            ).wait_for_publish(5)
            with condition:
                barrier_drained = condition.wait_for(
                    lambda: any(
                        signal["kind"] == "observation"
                        and signal["evidence_ids"] != probe_observation["evidence_ids"]
                        and any(
                            observation["sensor_id"] == "queue_probe"
                            for observation in signal.get("observations", [])
                        )
                        for signal in received
                    ),
                    timeout=60,
                )
            assert barrier_drained, "worker did not reach the drain barrier"
            validate_completed_signals(received, narratives)
            assert (
                sum(
                    s["kind"] == "observation"
                    and s["evidence_ids"] == received[0]["evidence_ids"]
                    for s in received
                )
                == 1
            )
            # Exercise real prose generation even when the assessment correctly chooses silence.
            sys.path.insert(0, str(Path.cwd()))
            from houseagent.house_bot import HouseBot
            from houseagent.judgment import JevJudge
            from houseagent.signals import EvidenceWindow

            evidence = EvidenceWindow(
                **received[0]["location"],
                observed_at=received[0]["observed_at"],
                observations=received[0]["observations"],
            )
            draft = HouseBot().generate_response(evidence.model_dump(mode="json"), None)
            assert draft and draft.strip(), "live writer returned an empty draft"
            accepted = JevJudge().review(evidence, draft, [])
            result = {
                "passed": True,
                "signals": received,
                "writer_model": os.getenv("NARRATIVE_MODEL", "gpt-5.6-terra"),
                "draft": draft,
                "draft_accepted": accepted,
                "duplicate_suppressed": True,
            }
            args.output.write_text(json.dumps(result, indent=2) + "\n")
            print(f"Live broker/API scenario passed; evidence: {args.output}")
            print(f"Jev: {activity['judgment']['model']}; draft accepted: {accepted}")
            return 0
        except Exception as error:
            args.output.write_text(
                json.dumps(
                    {
                        "passed": False,
                        "error_type": type(error).__name__,
                        "signals": received,
                    },
                    indent=2,
                )
                + "\n"
            )
            print(
                f"Live check failed ({type(error).__name__}); inspect {log_path} and {args.output}",
                file=sys.stderr,
            )
            return 1
        finally:
            for process in (agent, broker):
                if process is not None:
                    process.terminate()
                    try:
                        process.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
            client.disconnect()
            client.loop_stop()


if __name__ == "__main__":
    raise SystemExit(main())
