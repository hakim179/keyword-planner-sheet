import unittest

import modern_gui


class RecentSpreadsheetHelpersTests(unittest.TestCase):
    def test_normalize_spreadsheet_reference_extracts_id_from_url(self):
        result = modern_gui.normalize_spreadsheet_reference(
            "https://docs.google.com/spreadsheets/d/abc123/edit"
        )
        self.assertEqual(result["spreadsheet_id"], "abc123")
        self.assertEqual(result["url"], "https://docs.google.com/spreadsheets/d/abc123/edit")

    def test_merge_recent_spreadsheet_updates_existing_entry_without_duplicates(self):
        items = [
            {
                "name": "old",
                "spreadsheet_id": "abc123",
                "url": "https://docs.google.com/spreadsheets/d/abc123/edit",
            }
        ]
        updated = modern_gui.merge_recent_spreadsheet(
            items,
            {
                "name": "updated",
                "spreadsheet_id": "abc123",
                "url": "https://docs.google.com/spreadsheets/d/abc123/edit",
            },
        )
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["name"], "updated")


if __name__ == "__main__":
    unittest.main()
