"""Central retry, timeout, and progress handling for Google Ads requests."""

from dataclasses import dataclass
import random
import time

from google_ads_diagnostics import classify_google_ads_error
from workflow_cancellation import WorkflowCancelled


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 4
    timeout_seconds: float = 75.0
    initial_delay_seconds: float = 2.0
    max_delay_seconds: float = 20.0
    jitter_ratio: float = 0.2


DEFAULT_RETRY_POLICY = RetryPolicy()


def retry_category(error):
    """Return the stable category used to decide whether retrying is safe."""
    diagnostic = classify_google_ads_error(error, stage="Keyword Planner request")
    text = f"{type(error).__name__} {diagnostic['code']} {error}".lower()
    if any(marker in text for marker in (
        "deadline_exceeded", "service_unavailable", "unavailable", "internal",
        "connection reset", "connection aborted", "temporarily unavailable",
    )):
        return "transient"
    return diagnostic["category"]


def is_retryable(error):
    return retry_category(error) in {"transient", "quota"}


def _delay(policy, completed_attempt, random_fn):
    base = min(
        policy.max_delay_seconds,
        policy.initial_delay_seconds * (2 ** max(0, completed_attempt - 1)),
    )
    jitter = base * policy.jitter_ratio * random_fn()
    return min(policy.max_delay_seconds, base + jitter)


def call_with_retry(
    operation,
    *,
    policy=DEFAULT_RETRY_POLICY,
    event_callback=None,
    sleep_fn=time.sleep,
    monotonic_fn=time.monotonic,
    random_fn=random.random,
    cancel_event=None,
    workflow_control=None,
):
    """Call ``operation(timeout)`` and retry only safe transient failures."""
    notify = event_callback or (lambda _event: None)
    last_error = None
    for attempt in range(1, policy.max_attempts + 1):
        if workflow_control is not None:
            workflow_control.checkpoint(
                on_paused=lambda: notify({"state": "paused"}),
                on_resumed=lambda: notify({"state": "resumed"}),
            )
        if cancel_event is not None and cancel_event.is_set():
            raise WorkflowCancelled("Stopped before Google Ads request")
        started = monotonic_fn()
        notify({"state": "request", "attempt": attempt, "max_attempts": policy.max_attempts})
        try:
            result = operation(policy.timeout_seconds)
            notify({
                "state": "success",
                "attempt": attempt,
                "elapsed": max(0.0, monotonic_fn() - started),
            })
            return result
        except Exception as error:
            if isinstance(error, WorkflowCancelled):
                raise
            last_error = error
            category = retry_category(error)
            if attempt >= policy.max_attempts or not is_retryable(error):
                notify({"state": "failed", "attempt": attempt, "category": category, "error": error})
                raise
            delay = _delay(policy, attempt, random_fn)
            notify({
                "state": "backoff",
                "attempt": attempt + 1,
                "max_attempts": policy.max_attempts,
                "delay": delay,
                "category": category,
                "error": error,
            })
            remaining = delay
            while remaining > 0:
                if workflow_control is not None:
                    workflow_control.checkpoint(
                        on_paused=lambda: notify({"state": "paused"}),
                        on_resumed=lambda: notify({"state": "resumed"}),
                    )
                if cancel_event is not None and cancel_event.is_set():
                    raise WorkflowCancelled("Stopped during retry wait")
                notify({
                    "state": "countdown",
                    "attempt": attempt + 1,
                    "max_attempts": policy.max_attempts,
                    "remaining": max(1, int(remaining + 0.999)),
                })
                step = min(1.0, remaining)
                if workflow_control is not None:
                    started_wait = monotonic_fn()
                    workflow_control.wait_interruptibly(
                        step,
                        on_paused=lambda: notify({"state": "paused"}),
                        on_resumed=lambda: notify({"state": "resumed"}),
                    )
                    remaining -= min(step, max(0.0, monotonic_fn() - started_wait))
                    continue
                elif cancel_event is not None:
                    if cancel_event.wait(step):
                        raise WorkflowCancelled("Stopped during retry wait")
                else:
                    sleep_fn(step)
                remaining -= step
    raise last_error
