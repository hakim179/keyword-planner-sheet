import json
import tempfile
import unittest
from pathlib import Path

from service_account_info import get_service_account_email


class ServiceAccountEmailTests(unittest.TestCase):
    def test_returns_only_client_email(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "service-account.json"
            path.write_text(json.dumps({
                "client_email": "sheets@example.iam.gserviceaccount.com",
                "private_key": "secret-private-key",
                "private_key_id": "secret-key-id",
            }), encoding="utf-8")

            result = get_service_account_email(path)

            self.assertEqual("sheets@example.iam.gserviceaccount.com", result)
            self.assertNotIn("secret-private-key", result)
            self.assertNotIn("secret-key-id", result)

    def test_missing_or_invalid_file_returns_empty_text(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.json"
            invalid = Path(directory) / "invalid.json"
            invalid.write_text("not valid json", encoding="utf-8")

            self.assertEqual("", get_service_account_email(missing))
            self.assertEqual("", get_service_account_email(invalid))


if __name__ == "__main__":
    unittest.main()
