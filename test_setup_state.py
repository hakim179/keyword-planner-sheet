import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import setup_state


class SetupStateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.appdata = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"APPDATA": str(self.appdata)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    @property
    def directory(self):
        return self.appdata / "Keyword Planner Sheet"

    def write_settings(self, complete=True):
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / "settings.json").write_text(
            json.dumps({"setup_complete": complete, "customer_id": "1234567890"}), encoding="utf-8"
        )

    def write_service_account(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / "service-account.json").write_text(
            json.dumps({
                "type": "service_account",
                "client_email": "public-test@example.invalid",
                "private_key": "test-only-not-a-real-key",
            }),
            encoding="utf-8",
        )

    def write_ads(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / "google-ads.yaml").write_text(
            yaml.safe_dump({
                "developer_token": "test",
                "client_id": "test",
                "client_secret": "test",
                "refresh_token": "test-refresh-token",
                "use_proto_plus": True,
            }),
            encoding="utf-8",
        )

    def test_empty_appdata_is_incomplete(self):
        self.assertFalse(setup_state.is_setup_complete())

    def test_only_settings_is_incomplete(self):
        self.write_settings()
        self.assertFalse(setup_state.is_setup_complete())

    def test_missing_service_account_is_incomplete(self):
        self.write_settings(); self.write_ads()
        self.assertFalse(setup_state.is_setup_complete())

    def test_missing_google_ads_is_incomplete(self):
        self.write_settings(); self.write_service_account()
        self.assertFalse(setup_state.is_setup_complete())

    def test_all_valid_files_and_flag_are_complete(self):
        self.write_settings(); self.write_service_account(); self.write_ads()
        self.assertTrue(setup_state.is_setup_complete())


if __name__ == "__main__":
    unittest.main()
