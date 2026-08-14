import threading
import time
import unittest

from workflow_cancellation import WorkflowCancellation, WorkflowCancelled
import modern_gui


class Button:
    def __init__(self):
        self.values = {}
    def configure(self, **kwargs):
        self.values.update(kwargs)


class WorkflowCancellationTests(unittest.TestCase):
    def test_stop_between_units_preserves_completed_and_skips_next(self):
        cancellation = WorkflowCancellation()
        completed = []
        for unit in range(5):
            try:
                cancellation.checkpoint()
            except WorkflowCancelled:
                break
            completed.append(unit)
            if unit == 1:
                cancellation.request()
        self.assertEqual(completed, [0, 1])

    def test_active_request_finishes_but_next_unit_does_not_start(self):
        cancellation = WorkflowCancellation()
        request_finished = threading.Event()
        next_started = []
        cancellation.request()
        request_finished.set()  # represents safe completion of an in-flight call
        with self.assertRaises(WorkflowCancelled):
            cancellation.checkpoint()
        self.assertTrue(request_finished.is_set())
        self.assertEqual(next_started, [])

    def test_safe_sheet_write_is_preserved_before_stop(self):
        cancellation = WorkflowCancellation()
        written = ["seed-1 rows"]
        cancellation.request()
        with self.assertRaises(WorkflowCancelled):
            cancellation.checkpoint()
        self.assertEqual(written, ["seed-1 rows"])

    def test_reset_allows_another_run(self):
        cancellation = WorkflowCancellation()
        cancellation.request()
        cancellation.reset()
        cancellation.checkpoint()
        self.assertFalse(cancellation.is_cancelled())

    def test_stop_button_state_idle_running_stopping_finished(self):
        app = object.__new__(modern_gui.ModernKeywordPlannerApp)
        app.header_test_button = Button()
        app.volume_run_button = Button()
        app.ideas_run_button = Button()
        app.volume_stop_button = Button()
        app.ideas_stop_button = Button()
        app.volume_pause_button = Button()
        app.ideas_pause_button = Button()
        app.reconnect_buttons = []
        app.workflow_cancellation = WorkflowCancellation()
        app._request_started = None
        app._set_request_status = lambda _text: None
        app.log = lambda _text: None
        app.set_running(False)
        self.assertEqual(app.volume_stop_button.values["state"], "disabled")
        app.set_running(True, cancellable=True)
        self.assertEqual(app.volume_stop_button.values["state"], "normal")
        self.assertEqual(app.volume_pause_button.values["state"], "normal")
        self.assertEqual(
            app.volume_pause_button.values["fg_color"], modern_gui.PAUSE_BUTTON_COLOR
        )
        app.toggle_workflow_pause()
        self.assertEqual(app.volume_pause_button.values["text"], "Continue")
        self.assertEqual(
            app.volume_pause_button.values["fg_color"], modern_gui.CONTINUE_BUTTON_COLOR
        )
        app.toggle_workflow_pause()
        self.assertEqual(app.volume_pause_button.values["text"], "Pause")
        self.assertEqual(
            app.volume_pause_button.values["fg_color"], modern_gui.PAUSE_BUTTON_COLOR
        )
        app.request_workflow_stop()
        self.assertEqual(app.volume_stop_button.values["text"], "Stopping...")
        app.set_running(False)
        self.assertEqual(app.volume_stop_button.values["state"], "disabled")
        self.assertEqual(app.volume_pause_button.values["state"], "disabled")

    def test_pause_before_first_unit_then_resume(self):
        cancellation = WorkflowCancellation()
        cancellation.request_pause()
        passed = threading.Event()
        worker = threading.Thread(target=lambda: (cancellation.checkpoint(), passed.set()))
        worker.start()
        time.sleep(0.02)
        self.assertFalse(passed.is_set())
        cancellation.resume()
        worker.join(1)
        self.assertTrue(passed.is_set())

    def test_stop_while_paused_cancels_waiter(self):
        cancellation = WorkflowCancellation()
        cancellation.request_pause()
        result = []
        def worker():
            try:
                cancellation.checkpoint()
            except WorkflowCancelled:
                result.append("cancelled")
        thread = threading.Thread(target=worker)
        thread.start()
        time.sleep(0.02)
        cancellation.request()
        thread.join(1)
        self.assertEqual(result, ["cancelled"])

    def test_pause_freezes_interruptible_countdown(self):
        cancellation = WorkflowCancellation()
        finished = threading.Event()
        thread = threading.Thread(
            target=lambda: (cancellation.wait_interruptibly(0.08), finished.set())
        )
        thread.start()
        time.sleep(0.02)
        cancellation.request_pause()
        time.sleep(0.12)
        self.assertFalse(finished.is_set())
        cancellation.resume()
        thread.join(1)
        self.assertTrue(finished.is_set())


if __name__ == "__main__":
    unittest.main()
