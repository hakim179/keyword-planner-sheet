import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import modern_gui


class Variable:
    def __init__(self, value):
        self.value = value
    def get(self):
        return self.value


class Worksheet:
    def get_all_values(self):
        return [[], [], ["", "", "seed three"], ["", "", "seed four"]]


class RangeWorkflowCleanupTests(unittest.TestCase):
    def test_seed_collection_needs_only_seed_column(self):
        app = object.__new__(modern_gui.ModernKeywordPlannerApp)
        report = app.collect_seed_rows(Worksheet(), {
            "seed_col": "C", "start_row": 3, "end_row": 4,
        })
        self.assertEqual(report["seeds"], [
            {"seed": "seed three", "source_row": 3},
            {"seed": "seed four", "source_row": 4},
        ])

    def test_validation_needs_only_seed_column(self):
        app = object.__new__(modern_gui.ModernKeywordPlannerApp)
        app.ideas_vars = {
            "results_sheet": Variable("Results"), "start": Variable("3"),
            "end": Variable(""), "seed_col": Variable("AC"),
            "max_results": Variable("50"), "country": Variable("Egypt"),
            "language": Variable("Arabic"), "dry_run": Variable(True),
        }
        app.sheet_names_by_target = {"ideas": ["Input", "Results"]}
        with patch.object(app, "validate_common_sheet", return_value=("sheet-id", "Input")):
            result = app.validate_ideas_inputs()
        self.assertEqual(result["seed_col"], "AC")
        self.assertNotIn("family_id_col", result)
        self.assertNotIn("family_name_col", result)

    def test_new_result_schema_has_no_family_columns(self):
        self.assertNotIn("family_id", modern_gui.RESULT_HEADERS)
        self.assertNotIn("family_name", modern_gui.RESULT_HEADERS)
        self.assertEqual(modern_gui.RESULT_HEADERS[:3], ["run_id", "source_seed", "keyword"])

    def test_legacy_result_schema_keeps_alignment_with_blank_metadata(self):
        row = ["run", "seed", "idea", 10, "LOW", 1, 2, 3, "Egypt", "Arabic", "now"]
        adapted = modern_gui.adapt_result_row_for_headers(
            row, modern_gui.LEGACY_RESULT_HEADERS
        )
        self.assertEqual(adapted[:4], ["run", "", "", "seed"])

    def test_old_settings_are_ignored_and_not_saved(self):
        old = {
            "country": "Egypt", "family_id_column": "A",
            "family_name_column": "B", "family_id_col": "D",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch.object(modern_gui, "SETTINGS_FILE", path):
                loaded = modern_gui.load_settings()
                self.assertNotIn("family_id_column", loaded)
                self.assertNotIn("family_name_column", loaded)
                modern_gui.save_settings({**loaded, **old})
                saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertFalse(any("family" in key for key in saved))

    def test_ui_source_contains_no_family_controls(self):
        source = Path(modern_gui.__file__).read_text(encoding="utf-8")
        self.assertNotIn("Family ID Column", source)
        self.assertNotIn("Family Name Column", source)

    def test_fill_volume_workflow_has_no_family_dependency(self):
        import inspect
        source = inspect.getsource(modern_gui.ModernKeywordPlannerApp.run_volume)
        self.assertNotIn("family_id", source)
        self.assertNotIn("family_name", source)


if __name__ == "__main__":
    unittest.main()
