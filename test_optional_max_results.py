import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import modern_gui
from workflow_inputs import parse_optional_max_results


class Node:
    pass


class Metrics:
    avg_monthly_searches = 10
    competition_index = 20
    low_top_of_page_bid_micros = 1_000_000
    high_top_of_page_bid_micros = 2_000_000
    competition = Node()
    competition.name = "LOW"


class Idea:
    def __init__(self, text):
        self.text = text
        self.keyword_idea_metrics = Metrics()


class Request:
    def __init__(self):
        self.customer_id = ""
        self.language = ""
        self.geo_target_constants = []
        self.include_adult_keywords = False
        self.keyword_plan_network = None
        self.keyword_seed = Node()
        self.keyword_seed.keywords = []


class Pager:
    """Simulates transparent iteration across more than one API page."""
    def __iter__(self):
        yield from (Idea("one"), Idea("two"))
        yield from (Idea("three"), Idea("four"))


class Service:
    def generate_keyword_ideas(self, request, timeout):
        return Pager()


class Enums:
    class KeywordPlanNetworkEnum:
        GOOGLE_SEARCH = "GOOGLE_SEARCH"


class Client:
    enums = Enums()
    def get_service(self, _name):
        return Service()
    def get_type(self, _name):
        return Request()


class OptionalMaxResultsTests(unittest.TestCase):
    def test_blank_and_zero_mean_unlimited(self):
        self.assertIsNone(parse_optional_max_results(""))
        self.assertIsNone(parse_optional_max_results("  "))
        self.assertIsNone(parse_optional_max_results("0"))

    def test_positive_integer_is_preserved(self):
        self.assertEqual(parse_optional_max_results("100"), 100)

    def test_negative_non_numeric_and_decimal_are_rejected(self):
        for value in ("-1", "abc", "12.5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_optional_max_results(value)

    def test_unlimited_consumes_all_pager_results(self):
        ideas = modern_gui.get_keyword_ideas(
            Client(), "seed", "Egypt", "Arabic", None
        )
        self.assertEqual([idea["keyword"] for idea in ideas], ["one", "two", "three", "four"])

    def test_positive_limit_truncates_pager(self):
        ideas = modern_gui.get_keyword_ideas(
            Client(), "seed", "Egypt", "Arabic", 2
        )
        self.assertEqual([idea["keyword"] for idea in ideas], ["one", "two"])

    def test_old_saved_value_100_loads_normally(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps({"max_results": 100}), encoding="utf-8")
            with patch.object(modern_gui, "SETTINGS_FILE", path):
                settings = modern_gui.load_settings()
        self.assertEqual(settings["max_results"], "100")


if __name__ == "__main__":
    unittest.main()
