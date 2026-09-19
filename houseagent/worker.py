# ABOUTME: Moves slow office-event processing off the MQTT network thread.
# ABOUTME: Bounds queued work and drains accepted messages during shutdown.

from collections.abc import Callable
from queue import Full, Queue
from threading import Lock, Thread

import structlog


class MessageWorker:
    def __init__(
        self,
        process: Callable[[bytes], None],
        report_error: Callable[[str], None] | None = None,
        max_queue_size: int = 100,
    ):
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be positive")
        self._process = process
        self._report_error = report_error
        self._queue: Queue[bytes | None] = Queue(maxsize=max_queue_size)
        self._lock = Lock()
        self._closed = False
        self._queue_full_pending = False
        self._logger = structlog.get_logger(__name__)
        self._thread = Thread(target=self._run, name="office-events", daemon=True)
        self._thread.start()

    def submit(self, payload: bytes) -> bool:
        with self._lock:
            if self._closed:
                return False
            try:
                self._queue.put_nowait(payload)
                return True
            except Full:
                self._queue_full_pending = True
        self._logger.warning("worker.event_failed", code="queue_full")
        return False

    def _report(self, code: str) -> None:
        self._logger.warning("worker.event_failed", code=code)
        if self._report_error:
            try:
                self._report_error(code)
            except Exception:
                self._logger.warning("worker.error_reporting_failed")

    def _run(self) -> None:
        while True:
            payload = self._queue.get()
            try:
                if payload is None:
                    return
                self._process(payload)
            except Exception:
                self._report("processing_failed")
            finally:
                self._queue.task_done()
            with self._lock:
                report_queue_full = self._queue_full_pending
                self._queue_full_pending = False
            if report_queue_full:
                self._report("queue_full")

    def stop(self) -> None:
        with self._lock:
            enqueue_stop = not self._closed
            self._closed = True
        if enqueue_stop:
            self._queue.put(None)
        self._thread.join()
