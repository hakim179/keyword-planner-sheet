import unittest
import threading
import time

from google_ads_resilience import RetryPolicy, call_with_retry
from workflow_cancellation import WorkflowCancellation, WorkflowCancelled


class TemporaryError(Exception):
    pass


class GoogleAdsResilienceTests(unittest.TestCase):
    def policy(self, attempts=4):
        return RetryPolicy(
            max_attempts=attempts,
            timeout_seconds=75,
            initial_delay_seconds=1,
            max_delay_seconds=4,
            jitter_ratio=0,
        )

    def test_deadline_then_success_returns_once(self):
        calls = []
        waits = []
        def operation(timeout):
            calls.append(timeout)
            if len(calls) == 1:
                raise TemporaryError("DEADLINE_EXCEEDED")
            return ["one", "two"]
        result = call_with_retry(operation, policy=self.policy(), sleep_fn=waits.append)
        self.assertEqual(result, ["one", "two"])
        self.assertEqual(calls, [75, 75])
        self.assertEqual(sum(waits), 1)

    def test_retry_limit_raises_and_emits_failed(self):
        events = []
        calls = []
        def operation(_timeout):
            calls.append(1)
            raise TemporaryError("internal_error:DEADLINE_EXCEEDED")
        with self.assertRaises(TemporaryError):
            call_with_retry(
                operation, policy=self.policy(3), event_callback=events.append,
                sleep_fn=lambda _seconds: None,
            )
        self.assertEqual(len(calls), 3)
        self.assertEqual(events[-1]["state"], "failed")

    def test_permanent_error_is_not_retried(self):
        calls = []
        def operation(_timeout):
            calls.append(1)
            raise ValueError("INVALID_ARGUMENT")
        with self.assertRaises(ValueError):
            call_with_retry(operation, policy=self.policy(), sleep_fn=lambda _seconds: None)
        self.assertEqual(len(calls), 1)

    def test_timer_state_sequence_contains_request_backoff_retry_success(self):
        events = []
        calls = []
        def operation(_timeout):
            calls.append(1)
            if len(calls) == 1:
                raise TemporaryError("DEADLINE_EXCEEDED")
            return "ok"
        call_with_retry(
            operation, policy=self.policy(), event_callback=events.append,
            sleep_fn=lambda _seconds: None,
        )
        states = [event["state"] for event in events]
        self.assertEqual(states, ["request", "backoff", "countdown", "request", "success"])

    def test_cancellation_interrupts_backoff_without_retry(self):
        cancel = threading.Event()
        calls = []
        events = []
        def operation(_timeout):
            calls.append(1)
            raise TemporaryError("DEADLINE_EXCEEDED")
        def callback(event):
            events.append(event)
            if event["state"] == "backoff":
                cancel.set()
        started = time.monotonic()
        with self.assertRaises(WorkflowCancelled):
            call_with_retry(
                operation, policy=self.policy(), event_callback=callback,
                cancel_event=cancel,
            )
        self.assertEqual(len(calls), 1)
        self.assertLess(time.monotonic() - started, 0.5)

    def test_cancelled_before_first_request_makes_no_call(self):
        cancel = threading.Event()
        cancel.set()
        calls = []
        with self.assertRaises(WorkflowCancelled):
            call_with_retry(
                lambda _timeout: calls.append(1), policy=self.policy(),
                cancel_event=cancel,
            )
        self.assertEqual(calls, [])

    def test_pause_and_resume_freeze_backoff_remaining_time(self):
        control = WorkflowCancellation()
        calls = []
        events = []
        def operation(_timeout):
            calls.append(1)
            if len(calls) == 1:
                raise TemporaryError("DEADLINE_EXCEEDED")
            return "ok"
        def callback(event):
            events.append(event["state"])
            if event["state"] == "countdown" and not control.is_paused():
                control.request_pause()
                threading.Timer(0.12, control.resume).start()
        started = time.monotonic()
        result = call_with_retry(
            operation,
            policy=RetryPolicy(2, 1, 0.05, 0.05, 0),
            event_callback=callback,
            workflow_control=control,
        )
        self.assertEqual(result, "ok")
        self.assertEqual(len(calls), 2)
        self.assertIn("paused", events)
        self.assertIn("resumed", events)
        self.assertGreaterEqual(time.monotonic() - started, 0.15)


if __name__ == "__main__":
    unittest.main()
