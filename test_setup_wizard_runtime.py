import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import google_ads_runtime
import packaged_step4_self_test
from setup_wizard import FirstRunSetupWizard


class Variable:
    def __init__(self, value): self.value = value
    def get(self): return self.value


class SetupWizardRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.appdata = Path(self.temp.name)
        self.environment = patch.dict(os.environ, {"APPDATA": str(self.appdata)})
        self.environment.start()

    def tearDown(self):
        self.environment.stop()
        self.temp.cleanup()

    def wizard(self):
        wizard = object.__new__(FirstRunSetupWizard)
        wizard.spreadsheet_var = Variable("current-wizard-spreadsheet-id")
        return wizard

    def test_current_spreadsheet_id_is_saved_for_sheets_test(self):
        wizard = self.wizard()
        saved = wizard._save_spreadsheet_id()
        settings_path = self.appdata / "Keyword Planner Sheet" / "settings.json"
        self.assertEqual(saved, "current-wizard-spreadsheet-id")
        self.assertEqual(json.loads(settings_path.read_text(encoding="utf-8"))["spreadsheet_id"], saved)

    def test_test_all_prepares_once_before_both_tests(self):
        wizard = self.wizard()
        calls = []
        wizard._prepare_current_values = lambda **kwargs: calls.append(("save", kwargs))
        wizard.test_sheets = lambda prepared=False: calls.append(("sheets", prepared))
        wizard.test_ads = lambda prepared=False: calls.append(("ads", prepared))
        wizard.test_all()
        self.assertEqual(calls[0][0], "save")
        self.assertEqual(calls[1:], [("sheets", True), ("ads", True)])

    def test_shared_runtime_loads_exact_appdata_file_and_returns_two_accounts(self):
        expected_path = self.appdata / "Keyword Planner Sheet" / "google-ads.yaml"
        response = Mock(resource_names=["customers/1234567890", "customers/9876543210"])
        service = Mock()
        service.list_accessible_customers.return_value = response
        client = Mock()
        client.get_service.return_value = service
        with patch.object(google_ads_runtime.GoogleAdsClient, "load_from_storage", return_value=client) as loader:
            returned_client, returned_response = google_ads_runtime.list_accessible_customers()
        loader.assert_called_once_with(str(expected_path), version="v24")
        client.get_service.assert_called_once_with("CustomerService")
        service.list_accessible_customers.assert_called_once_with()
        self.assertIs(returned_client, client)
        self.assertEqual(len(returned_response.resource_names), 2)

    def test_frozen_mode_does_not_change_appdata_path(self):
        expected_path = self.appdata / "Keyword Planner Sheet" / "google-ads.yaml"
        with patch.object(google_ads_runtime.sys, "frozen", True, create=True), patch.object(
            google_ads_runtime.GoogleAdsClient, "load_from_storage", return_value=Mock()
        ) as loader:
            google_ads_runtime.load_appdata_client()
        loader.assert_called_once_with(str(expected_path), version="v24")

    def test_service_availability_never_loads_credentials(self):
        with patch.object(google_ads_runtime.GoogleAdsClient, "load_from_storage") as storage_loader:
            result = google_ads_runtime.service_availability()
        storage_loader.assert_not_called()
        self.assertEqual(result["CustomerService"], "available")
        self.assertEqual(result["KeywordPlanIdeaService"], "available")
        self.assertEqual(result["api_version"], "v24")

    def test_packaged_self_test_reports_only_safe_results(self):
        settings_dir = self.appdata / "Keyword Planner Sheet"
        settings_dir.mkdir(parents=True)
        (settings_dir / "settings.json").write_text(
            json.dumps({"spreadsheet_id": "current-wizard-spreadsheet-id", "customer_id": "1234567890"}), encoding="utf-8"
        )
        output = Path(self.temp.name) / "result.json"
        response = Mock(resource_names=["customers/1", "customers/2"])
        ads_client = Mock()
        ads_client.get_type.return_value = Mock()
        ads_client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH = 1
        with patch.object(packaged_step4_self_test.Credentials, "from_service_account_file", return_value=Mock()), patch.object(
            packaged_step4_self_test.gspread, "authorize"
        ) as authorize, patch.object(
            packaged_step4_self_test, "list_accessible_customers", return_value=(ads_client, response)
        ):
            authorize.return_value.open_by_key.return_value = Mock()
            result = packaged_step4_self_test.run(output)
        self.assertEqual(result["sheets"], "connected")
        self.assertEqual(result["ads"], "connected")
        self.assertEqual(result["keyword_planner"], "connected")
        self.assertEqual(result["accessible_accounts"], 2)
        output_text = output.read_text(encoding="utf-8")
        self.assertNotIn("current-wizard-spreadsheet-id", output_text)


if __name__ == "__main__":
    unittest.main()
