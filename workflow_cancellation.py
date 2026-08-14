"""Cooperative cancellation primitives for background workflows."""

import threading
import time


class WorkflowCancelled(Exception):
    """Raised at a safe cancellation checkpoint."""


class WorkflowCancellation:
    def __init__(self):
        self.event = threading.Event()
        self.pause_event = threading.Event()
        self._condition = threading.Condition()

    def reset(self):
        with self._condition:
            self.event.clear()
            self.pause_event.clear()
            self._condition.notify_all()

    def request(self):
        with self._condition:
            self.event.set()
            self.pause_event.clear()
            self._condition.notify_all()

    def request_pause(self):
        with self._condition:
            if not self.event.is_set():
                self.pause_event.set()
                self._condition.notify_all()

    def resume(self):
        with self._condition:
            self.pause_event.clear()
            self._condition.notify_all()

    def is_cancelled(self):
        return self.event.is_set()

    def is_paused(self):
        return self.pause_event.is_set()

    def checkpoint(self, on_paused=None, on_resumed=None):
        announced = False
        with self._condition:
            while self.pause_event.is_set() and not self.event.is_set():
                if not announced and on_paused is not None:
                    on_paused()
                    announced = True
                self._condition.wait()
            if self.event.is_set():
                raise WorkflowCancelled("Stopped by user")
        if announced and on_resumed is not None:
            on_resumed()

    def wait_interruptibly(self, seconds, on_paused=None, on_resumed=None):
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            self.checkpoint(on_paused=on_paused, on_resumed=on_resumed)
            started = time.monotonic()
            with self._condition:
                self._condition.wait(timeout=min(0.1, remaining))
            if not self.pause_event.is_set():
                remaining -= max(0.0, time.monotonic() - started)
        self.checkpoint(on_paused=on_paused, on_resumed=on_resumed)
        return False
