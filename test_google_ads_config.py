import unittest
import tempfile
from pathlib import Path

import yaml

from google_ads_config import normalize_login_customer_id, save_google_ads_config


class GoogleAdsConfigTests(unittest.TestCase):
    def test_empty_login_customer_id_is_omitted(self):
        with self.subTest("empty values"):
            for value in (None, "", "  ", "null"):
                with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / "google-ads.yaml"
                    saved = save_google_ads_config(
                        path, {"developer_token": "test", "login_customer_id": value}
                    )
                    self.assertNotIn("login_customer_id", saved)
                    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
                    self.assertNotIn("login_customer_id", parsed)

    def test_dashed_login_customer_id_is_normalized(self):
        self.assertEqual(normalize_login_customer_id("229-213-0719"), "2292130719")

    def test_customer_resource_name_is_normalized(self):
        self.assertEqual(
            normalize_login_customer_id("customers/2292130719"), "2292130719"
        )

    def test_short_login_customer_id_has_clear_error(self):
        with self.assertRaisesRegex(ValueError, "exactly 10 digits"):
            normalize_login_customer_id("123-456")

    def test_saved_login_customer_id_is_double_quoted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "google-ads.yaml"
            save_google_ads_config(path, {"login_customer_id": "229-213-0719"})
            self.assertIn(
                'login_customer_id: "2292130719"', path.read_text(encoding="utf-8")
            )


if __name__ == "__main__":
    unittest.main()
