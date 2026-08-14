import tempfile
import unittest
from pathlib import Path

from google_ads_targeting import GoogleAdsTargetingService


class Item:
    def __init__(self, name, resource_name):
        self.name = name
        self.resource_name = resource_name


class Row:
    def __init__(self, country=None, language=None):
        self.geo_target_constant = country
        self.language_constant = language


class Service:
    def search(self, customer_id, query):
        self.customer_id = customer_id
        if "geo_target_constant" in query:
            return [
                Row(country=Item("Egypt", "geoTargetConstants/2818")),
                Row(country=Item("France", "geoTargetConstants/2250")),
                Row(country=Item("United States", "geoTargetConstants/2840")),
            ]
        return [
            Row(language=Item("Arabic", "languageConstants/1019")),
            Row(language=Item("English", "languageConstants/1000")),
            Row(language=Item("French", "languageConstants/1002")),
        ]


class Client:
    def __init__(self):
        self.service = Service()
    def get_service(self, name):
        assert name == "GoogleAdsService"
        return self.service


class TargetingTests(unittest.TestCase):
    def test_official_resources_refresh_and_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            target = GoogleAdsTargetingService(Path(directory) / "targets.json")
            countries, languages = target.refresh(Client(), "1234567890")
            self.assertGreater(len(countries), 1)
            self.assertEqual(target.resolve_country("France"), "geoTargetConstants/2250")
            self.assertEqual(target.resolve_language("French"), "languageConstants/1002")
            cached = GoogleAdsTargetingService(Path(directory) / "targets.json")
            self.assertEqual(cached.resolve_country("United States"), "geoTargetConstants/2840")

    def test_legacy_defaults_resolve_without_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            target = GoogleAdsTargetingService(Path(directory) / "missing.json")
            self.assertEqual(target.resolve_country("Egypt"), "geoTargetConstants/2818")
            self.assertEqual(target.resolve_language("Arabic"), "languageConstants/1019")
            self.assertEqual(target.resolve_language("English"), "languageConstants/1000")


if __name__ == "__main__":
    unittest.main()
