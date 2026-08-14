import unittest

from google_sheets_tabs import resolve_worksheet


class Worksheet:
    def __init__(self, title, sheet_id):
        self.title = title
        self.id = sheet_id


class Spreadsheet:
    def __init__(self, worksheets):
        self._worksheets = worksheets
    def worksheets(self):
        return self._worksheets


class SheetTabTests(unittest.TestCase):
    def setUp(self):
        self.first = Worksheet(" أول تبويب ", 0)
        self.second = Worksheet("Second", 12)
        self.sheet = Spreadsheet([self.first, self.second])

    def test_first_tab_with_zero_id_resolves(self):
        self.assertIs(resolve_worksheet(self.sheet, " أول تبويب "), self.first)

    def test_second_tab_still_resolves(self):
        self.assertIs(resolve_worksheet(self.sheet, "Second"), self.second)

    def test_trailing_spaces_are_identity_not_normalized(self):
        with self.assertRaises(LookupError):
            resolve_worksheet(self.sheet, " أول تبويب")


if __name__ == "__main__":
    unittest.main()
