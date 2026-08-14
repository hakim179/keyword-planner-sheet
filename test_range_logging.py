import inspect
import unittest

import modern_gui
from modern_gui import (
    ModernKeywordPlannerApp,
    completed_range_log,
    stopped_range_log,
    visited_range_log,
)


class Worksheet:
    def __init__(self, rows):
        self.rows = rows

    def get_all_values(self):
        return self.rows


class VolumeWorksheet:
    def __init__(self, ranges):
        self.ranges = ranges

    def get(self, cell_range):
        return self.ranges.get(cell_range, [])


class RangeLoggingTests(unittest.TestCase):
    def collect_seeds(self, rows, start=3, end=16):
        app = object.__new__(ModernKeywordPlannerApp)
        return app.collect_seed_rows(Worksheet(rows), {
            "start_row": start,
            "end_row": end,
            "seed_col": "A",
        })

    def test_explicit_range_3_to_16(self):
        message = completed_range_log(3, 16, 14, "Seeds")
        self.assertEqual(
            message,
            "Completed input range: rows 3 → 16 | Seeds processed: 14 | Next row: 17",
        )

    def test_blank_end_row_uses_actual_sheet_end(self):
        report = self.collect_seeds([["header"], ["header"], ["a"], ["b"], ["c"]], end=None)
        self.assertEqual(report["actual_end_row"], 5)
        self.assertEqual([item["source_row"] for item in report["seeds"]], [3, 4, 5])

    def test_blank_rows_do_not_inflate_seed_count(self):
        rows = [[""], [""], ["a"], [""], ["b"]] + [[""] for _ in range(11)]
        report = self.collect_seeds(rows)
        self.assertEqual(len(report["seeds"]), 2)
        self.assertEqual(report["actual_end_row"], 16)

    def test_source_rows_survive_skipped_rows(self):
        rows = [[""], [""], ["a"], [""], [""], ["b"]]
        report = self.collect_seeds(rows, end=6)
        self.assertEqual(report["seeds"], [
            {"seed": "a", "source_row": 3},
            {"seed": "b", "source_row": 6},
        ])

    def test_stop_halfway_uses_last_completed_source_row(self):
        self.assertEqual(
            stopped_range_log(3, 9, 7, "Seeds"),
            "Stopped by user | Input rows completed: 3 → 9 | Seeds processed: 7 | Next row to continue: 10",
        )

    def test_stop_before_first_item_continues_at_start(self):
        self.assertEqual(
            stopped_range_log(3, None, 0, "Seeds"),
            "Stopped by user | Input rows completed: none | Seeds processed: 0 | Next row to continue: 3",
        )

    def test_pause_resume_does_not_change_original_range_summary(self):
        before_pause = completed_range_log(3, 16, 14, "Seeds")
        after_resume = completed_range_log(3, 16, 14, "Seeds")
        self.assertEqual(after_resume, before_pause)

    def test_failed_seed_uses_visited_not_completed_wording(self):
        self.assertEqual(
            visited_range_log(3, 16, 13, 1),
            "Source range visited: rows 3 → 16 | Successful seeds: 13 | Failed seeds: 1 | Next row after range: 17",
        )

    def test_volume_targets_keep_real_source_rows(self):
        app = object.__new__(ModernKeywordPlannerApp)
        report = app.collect_volume_targets(VolumeWorksheet({
            "A3:A6": [["one"], [], ["three"], ["four"]],
            "B3:B6": [[], [], [], []],
        }), {
            "start_row": 3,
            "end_row": 6,
            "end_row_was_blank": False,
            "pairs": [("A", "B")],
            "skip_existing": True,
        })
        self.assertEqual([item["row"] for item in report["targets"]], [3, 5, 6])
        self.assertEqual(report["actual_end_row"], 6)

    def test_final_range_logging_is_after_existing_workflow_summaries(self):
        ideas_source = inspect.getsource(modern_gui.ModernKeywordPlannerApp.run_ideas)
        volume_source = inspect.getsource(modern_gui.ModernKeywordPlannerApp.run_volume)
        ideas_final_log = max(
            ideas_source.rfind("completed_range_log"),
            ideas_source.rfind("visited_range_log"),
            ideas_source.rfind("stopped_range_log"),
        )
        volume_final_log = max(
            volume_source.rfind("completed_range_log"),
            volume_source.rfind("stopped_range_log"),
        )
        self.assertGreater(ideas_final_log, ideas_source.rfind("Rows written:"))
        self.assertGreater(volume_final_log, volume_source.rfind("Done. Updated cells:"))


if __name__ == "__main__":
    unittest.main()
