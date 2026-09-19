# ABOUTME: Replays captured agent batches through the real office signal pipeline.
# ABOUTME: Uses an isolated loopback broker and preserves historical receipt clocks.

import argparse
import ast
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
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
from typing import Any, Iterator
from uuid import uuid4

from dotenv import load_dotenv
import paho.mqtt.client as mqtt

from houseagent.agent_listener import AgentListener
from houseagent.house_bot import HouseBot
from houseagent.judgment import JevJudge


MESSAGE_MARKER = "] Message: "
PROVIDER_ERROR_CODES = {"judgment_failed", "narrative_failed", "review_failed"}


class ReplayParseError(ValueError):
    """A stable error for an unusable captured batch."""


@dataclass(frozen=True)
class ReplayRecord:
    batch_index: int
    line_number: int
    received_at: datetime
    payload: bytes
    message_count: int


def _nonnegative(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be zero or greater")
    return parsed


def _positive(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="replay-logs",
        description=(
            "Replay captured Docker house-agent batches through the real listener, "
            "Jev judge, writer, and an isolated loopback MQTT broker."
        ),
    )
    parser.add_argument("--log", required=True, type=Path, help="captured agent log")
    parser.add_argument(
        "--start", type=_nonnegative, default=0, help="first Message batch index"
    )
    parser.add_argument(
        "--limit", type=_positive, default=40, help="maximum batch-index span"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".scratch/replay-logs.json"),
        help="JSON result path (default: .scratch/replay-logs.json)",
    )
    return parser


def validate_paths(source: Path, output: Path) -> None:
    source_path = source.resolve()
    if (
        output.resolve() == source_path
        or output.with_suffix(".broker.log").resolve() == source_path
    ):
        raise ValueError("output files would overwrite input log")


def replay_passed(
    parse_errors: list[dict[str, Any]], operational_errors: dict[str, int]
) -> bool:
    return not parse_errors and not any(
        count for code, count in operational_errors.items() if code != "invalid_input"
    )


def parse_log_line(
    line: str, *, batch_index: int, line_number: int
) -> ReplayRecord | None:
    if MESSAGE_MARKER not in line:
        return None
    prefix, payload_repr = line.split(MESSAGE_MARKER, 1)
    timestamp_text = prefix.split(maxsplit=1)[0]
    try:
        received_at = datetime.fromisoformat(timestamp_text.replace("Z", "+00:00"))
    except ValueError as error:
        raise ReplayParseError("invalid Docker receipt timestamp") from error
    if received_at.tzinfo is None or received_at.utcoffset() is None:
        raise ReplayParseError("Docker receipt timestamp must include an offset")
    try:
        payload = ast.literal_eval(payload_repr.strip())
    except (SyntaxError, ValueError) as error:
        raise ReplayParseError("payload is not a Python literal") from error
    if not isinstance(payload, bytes):
        raise ReplayParseError("payload literal must be bytes")
    try:
        decoded = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReplayParseError("payload bytes must contain JSON") from error
    if not isinstance(decoded, dict) or not isinstance(decoded.get("messages"), list):
        raise ReplayParseError("payload JSON must contain a messages list")
    return ReplayRecord(
        batch_index=batch_index,
        line_number=line_number,
        received_at=received_at.astimezone(timezone.utc),
        payload=payload,
        message_count=len(decoded["messages"]),
    )


def read_log(
    path: Path, *, start: int, limit: int
) -> tuple[list[ReplayRecord], list[dict[str, Any]]]:
    records: list[ReplayRecord] = []
    errors: list[dict[str, Any]] = []
    batch_index = -1
    stop = start + limit
    with path.open(errors="replace") as source:
        for line_number, line in enumerate(source, start=1):
            if MESSAGE_MARKER not in line:
                continue
            batch_index += 1
            if batch_index < start:
                continue
            if batch_index >= stop:
                break
            try:
                record = parse_log_line(
                    line, batch_index=batch_index, line_number=line_number
                )
            except ReplayParseError as error:
                errors.append(
                    {
                        "batch_index": batch_index,
                        "line_number": line_number,
                        "error": str(error),
                    }
                )
            else:
                assert record is not None
                records.append(record)
    return records, errors


class TracingJevJudge(JevJudge):
    """Record real Jev answer scores without changing judgment behavior."""

    def __init__(self) -> None:
        super().__init__()
        self.traces: list[dict[str, Any]] = []

    def _system_one(self, state: dict[str, Any], questions: dict[str, Any]):
        response = super()._system_one(state, questions)
        self.traces.append(
            {
                "model": response.model,
                "questions": list(questions),
                "answers": {
                    name: {
                        field: getattr(answer, field, None)
                        for field in ("choice", "confidence", "probabilities", "noul")
                    }
                    for name, answer in response.answers.items()
                },
            }
        )
        return response


class TopicRecorder:
    def __init__(self, signal_topic: str, narrative_topic: str, barrier_topic: str):
        self.signal_topic = signal_topic
        self.narrative_topic = narrative_topic
        self.barrier_topic = barrier_topic
        self.signals: list[dict[str, Any]] = []
        self.narratives: list[str] = []
        self.barriers: set[str] = set()
        self.condition = Condition()
        self.subscribed = Event()

    def on_connect(self, client, userdata, flags, reason_code, properties):
        client.subscribe(self.barrier_topic.rsplit("/", 1)[0] + "/#", qos=1)

    def on_subscribe(self, client, userdata, mid, reason_codes, properties):
        self.subscribed.set()

    def on_message(self, client, userdata, message):
        with self.condition:
            if message.topic == self.signal_topic:
                self.signals.append(json.loads(message.payload))
            elif message.topic == self.narrative_topic:
                self.narratives.append(message.payload.decode())
            elif message.topic == self.barrier_topic:
                self.barriers.add(message.payload.decode())
            self.condition.notify_all()

    def drain(self, client: mqtt.Client) -> None:
        token = uuid4().hex
        receipt = client.publish(self.barrier_topic, token, qos=1)
        receipt.wait_for_publish(5)
        if receipt.rc != mqtt.MQTT_ERR_SUCCESS or not receipt.is_published():
            raise RuntimeError("replay barrier publish failed")
        with self.condition:
            if not self.condition.wait_for(lambda: token in self.barriers, timeout=5):
                raise RuntimeError("replay barrier was not received")


@contextmanager
def isolated_broker(log_path: Path) -> Iterator[int]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = None
    with log_path.open("w") as broker_log:
        try:
            process = subprocess.Popen(
                ["mosquitto", "-p", str(port)],
                stdout=broker_log,
                stderr=broker_log,
            )
            deadline = time.monotonic() + 10
            while True:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    if time.monotonic() >= deadline or process.poll() is not None:
                        raise RuntimeError("isolated broker failed to start")
                    time.sleep(0.05)
            yield port
        finally:
            if process is not None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


@contextmanager
def topic_environment(topics: dict[str, str]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in topics}
    os.environ.update(topics)
    try:
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def run_replay(
    records: list[ReplayRecord],
    *,
    parse_errors: list[dict[str, Any]],
    output: Path,
    source_log: Path,
    start: int,
    limit: int,
) -> dict[str, Any]:
    prefix = f"validation/{uuid4().hex}"
    topics = {
        "SIGNAL_TOPIC": f"{prefix}/signals",
        "NOTIFICATION_TOPIC": f"{prefix}/narrative",
    }
    barrier_topic = f"{prefix}/barrier"
    recorder = TopicRecorder(
        topics["SIGNAL_TOPIC"], topics["NOTIFICATION_TOPIC"], barrier_topic
    )
    judge = TracingJevJudge()
    writer = HouseBot()
    clock = [records[0].received_at]
    batch_results: list[dict[str, Any]] = []
    broker_log = output.with_suffix(".broker.log")
    with isolated_broker(broker_log) as port, topic_environment(topics):
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"replay-{uuid4().hex[:8]}",
        )
        client.on_connect = recorder.on_connect
        client.on_subscribe = recorder.on_subscribe
        client.on_message = recorder.on_message
        try:
            client.connect("127.0.0.1", port)
            client.loop_start()
            if not recorder.subscribed.wait(5):
                raise RuntimeError("replay subscriber was not ready")
            listener = AgentListener(
                client,
                judge=judge,
                house_bot=writer,
                clock=lambda: clock[0],
            )
            for record in records:
                clock[0] = record.received_at
                signal_start = len(recorder.signals)
                narrative_start = len(recorder.narratives)
                trace_start = len(judge.traces)
                cooldown_active = (
                    listener.last_narrative_at is not None
                    and clock[0] - listener.last_narrative_at
                    < listener.narrative_cooldown
                )
                listener.process_payload(record.payload)
                recorder.drain(client)
                batch_signals = recorder.signals[signal_start:]
                batch_results.append(
                    {
                        "batch_index": record.batch_index,
                        "line_number": record.line_number,
                        "received_at": record.received_at.isoformat(),
                        "message_count": record.message_count,
                        "signal_counts": dict(
                            Counter(signal["kind"] for signal in batch_signals)
                        ),
                        "operational_error_codes": dict(
                            Counter(
                                signal["error_code"]
                                for signal in batch_signals
                                if signal["kind"] == "operational"
                            )
                        ),
                        "narration_eligible": any(
                            signal["kind"] == "activity"
                            and signal["judgment"]["narrate"]
                            for signal in batch_signals
                        ),
                        "cooldown_active_before": cooldown_active,
                        "narratives": recorder.narratives[narrative_start:],
                        "judge_traces": judge.traces[trace_start:],
                    }
                )
        finally:
            client.disconnect()
            client.loop_stop()
    signal_counts = Counter(signal["kind"] for signal in recorder.signals)
    error_counts = Counter(
        signal["error_code"]
        for signal in recorder.signals
        if signal["kind"] == "operational"
    )
    return {
        "passed": replay_passed(parse_errors, error_counts),
        "source": {
            "log": str(source_log),
            "start": start,
            "limit": limit,
            "selected_batches": len(records),
            "selected_messages": sum(record.message_count for record in records),
            "receipt_start": records[0].received_at.isoformat(),
            "receipt_end": records[-1].received_at.isoformat(),
            "receipt_span_seconds": (
                records[-1].received_at - records[0].received_at
            ).total_seconds(),
        },
        "writer_model": writer.model,
        "cooldown_seconds": int(listener.narrative_cooldown.total_seconds()),
        "parse_errors": parse_errors,
        "signal_counts": dict(signal_counts),
        "operational_error_codes": dict(error_counts),
        "provider_error_count": sum(
            count
            for code, count in error_counts.items()
            if code in PROVIDER_ERROR_CODES
        ),
        "operational_failure_count": sum(
            count for code, count in error_counts.items() if code != "invalid_input"
        ),
        "signals": recorder.signals,
        "narratives": recorder.narratives,
        "batches": batch_results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    load_dotenv(".env")
    if not args.log.is_file():
        parser.error(f"log does not exist: {args.log}")
    missing = [
        key for key in ("TYPESAFE_API_KEY", "OPENAI_API_KEY") if not os.getenv(key)
    ]
    if missing:
        parser.error(".env must define TYPESAFE_API_KEY and OPENAI_API_KEY")
    if shutil.which("mosquitto") is None:
        parser.error("mosquitto is required")
    try:
        validate_paths(args.log, args.output)
    except ValueError as error:
        parser.error(str(error))
    records, parse_errors = read_log(args.log, start=args.start, limit=args.limit)
    if not records:
        parser.error("selected range contains no valid Message batches")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = run_replay(
            records,
            parse_errors=parse_errors,
            output=args.output,
            source_log=args.log,
            start=args.start,
            limit=args.limit,
        )
    except Exception as error:
        args.output.write_text(
            json.dumps(
                {
                    "passed": False,
                    "error_type": type(error).__name__,
                    "parse_errors": parse_errors,
                },
                indent=2,
            )
            + "\n"
        )
        print(f"Replay failed; inspect {args.output}", file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(
        f"Replayed {len(records)} batches; signals={result['signal_counts']}; "
        f"narratives={len(result['narratives'])}; evidence={args.output}"
    )
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
