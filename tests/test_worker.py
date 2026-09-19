# ABOUTME: Exercises bounded background processing with real threads and queues.
# ABOUTME: Verifies ordering, overflow reporting, failure isolation, and shutdown.

from threading import Event, Thread, current_thread

from houseagent import worker


def test_worker_processes_in_order_and_drains_on_stop():
    received = []
    runner = worker.MessageWorker(received.append, max_queue_size=4)
    assert runner.submit(b"first")
    assert runner.submit(b"second")
    runner.stop()
    assert received == [b"first", b"second"]
    assert not runner.submit(b"after stop")
    runner.stop()


def test_full_queue_rejects_without_blocking_and_reports_overflow(capsys):
    entered, release = Event(), Event()
    received, failures = [], []

    def process(payload):
        entered.set()
        assert release.wait(2)
        received.append(payload)

    runner = worker.MessageWorker(process, failures.append, max_queue_size=1)
    try:
        assert runner.submit(b"running")
        assert entered.wait(2)
        assert runner.submit(b"queued")
        assert not runner.submit(b"overflow")
        assert failures == []
    finally:
        release.set()
        runner.stop()
    assert received == [b"running", b"queued"]
    assert failures == ["queue_full"]
    assert "queue_full" in capsys.readouterr().out


def test_worker_recovers_from_processing_and_error_reporting_failures(capsys):
    received = []

    def process(payload):
        if payload == b"bad":
            raise ValueError("private payload must not be logged")
        received.append(payload)

    def report(code):
        assert code == "processing_failed"
        raise RuntimeError("reporting failed")

    runner = worker.MessageWorker(process, report)
    assert runner.submit(b"bad")
    assert runner.submit(b"good")
    runner.stop()
    assert received == [b"good"]
    output = capsys.readouterr().out
    assert "processing_failed" in output
    assert "error_reporting_failed" in output
    assert "private payload" not in output


def test_worker_rejects_unbounded_queue():
    import pytest

    with pytest.raises(ValueError):
        worker.MessageWorker(lambda payload: None, max_queue_size=0)


def test_queue_overflow_reporting_runs_on_worker_thread():
    entered, release, reported = Event(), Event(), Event()
    report_threads = []

    def process(payload):
        entered.set()
        assert release.wait(2)

    def report(code):
        report_threads.append((code, current_thread().name))
        reported.set()

    runner = worker.MessageWorker(process, report, max_queue_size=1)
    try:
        assert runner.submit(b"running")
        assert entered.wait(2)
        assert runner.submit(b"queued")
        assert not runner.submit(b"overflow")
        assert not reported.is_set()
        release.set()
        assert reported.wait(2)
    finally:
        release.set()
        runner.stop()

    assert report_threads == [("queue_full", "office-events")]


def test_stop_does_not_deadlock_when_queue_is_full():
    entered, release = Event(), Event()

    def process(payload):
        entered.set()
        assert release.wait(2)

    runner = worker.MessageWorker(process, max_queue_size=1)
    assert runner.submit(b"running")
    assert entered.wait(2)
    assert runner.submit(b"queued")

    stopping = Thread(target=runner.stop)
    stopping.start()
    release.set()
    stopping.join(2)

    assert not stopping.is_alive()
