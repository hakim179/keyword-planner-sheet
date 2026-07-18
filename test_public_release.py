import ast
import unittest
from pathlib import Path
from unittest.mock import patch

import config
import google_ads_runtime
import modern_gui
from google.ads.googleads.client import GoogleAdsClient
from google.auth.credentials import AnonymousCredentials


ROOT = Path(__file__).resolve().parent
FORBIDDEN_CREDENTIAL_FILES = {"settings.json", "service-account.json", "google-ads.yaml"}
PERSONAL_MARKERS = (
    "1Sz" + "Mrb",
    "93984" + "57117",
    "22921" + "30719",
    "king" + " store",
    "king -" + "store-keyword-en",
)


class PublicReleaseTests(unittest.TestCase):
    def test_public_defaults_are_blank(self):
        self.assertEqual(config.SPREADSHEET_ID, "")
        self.assertEqual(config.CUSTOMER_ID, "")
        self.assertEqual(modern_gui.DEFAULT_SETTINGS["customer_id"], "")
        self.assertEqual(modern_gui.DEFAULT_SETTINGS["recent_spreadsheets"], [])

    def test_project_sources_have_no_personal_markers(self):
        suffixes = {".py", ".json", ".iss", ".spec", ".ps1"}
        for path in ROOT.rglob("*"):
            excluded = {"build", "dist", ".venv", ".git", "installer-output"}
            relative_parts = set(path.relative_to(ROOT).parts)
            if path.is_file() and path.suffix.lower() in suffixes and not excluded.intersection(relative_parts):
                text = path.read_text(encoding="utf-8", errors="ignore").lower()
                for marker in PERSONAL_MARKERS:
                    self.assertNotIn(marker.lower(), text, str(path))

    def test_release_inputs_do_not_bundle_credentials(self):
        spec = (ROOT / "Keyword Planner Sheet.spec").read_text(encoding="utf-8")
        installer = (ROOT / "installer" / "KeywordPlannerSheet.iss").read_text(encoding="utf-8")
        for name in FORBIDDEN_CREDENTIAL_FILES:
            self.assertNotIn(name, spec)
            self.assertNotIn(name, installer)

    def test_existing_dist_contains_no_credential_files(self):
        dist = ROOT / "dist"
        if not dist.exists():
            self.skipTest("dist has not been built")
        bundled_names = {path.name.lower() for path in dist.rglob("*") if path.is_file()}
        self.assertTrue(FORBIDDEN_CREDENTIAL_FILES.isdisjoint(bundled_names))

    def test_customer_service_uses_selected_v24_version(self):
        fake_client = unittest.mock.Mock()
        with patch.object(google_ads_runtime.GoogleAdsClient, "load_from_storage", return_value=fake_client) as loader:
            client = google_ads_runtime.load_client("safe-test.yaml")
            client.get_service("CustomerService")
        loader.assert_called_once_with("safe-test.yaml", version="v24")
        fake_client.get_service.assert_called_once_with("CustomerService")

    def test_installed_client_contains_customer_service(self):
        client = GoogleAdsClient(AnonymousCredentials(), "test-only-token")
        service = client.get_service("CustomerService")
        self.assertIn(".services.customer_service.", type(service).__module__)

    def test_no_automatic_connection_test_in_constructor(self):
        tree = ast.parse((ROOT / "modern_gui.py").read_text(encoding="utf-8"))
        app_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "ModernKeywordPlannerApp")
        constructor = next(node for node in app_class.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
        calls = [node for node in ast.walk(constructor) if isinstance(node, ast.Call)]
        self.assertFalse(any(isinstance(call.func, ast.Attribute) and call.func.attr == "test_connections" for call in calls))


if __name__ == "__main__":
    unittest.main()
