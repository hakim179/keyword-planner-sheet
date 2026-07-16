import unittest
from pathlib import Path

from google_ads_diagnostics import (
    classify_google_ads_error,
    format_runtime_google_ads_diagnostic,
)


class TextError(Exception):
    pass


class FakeErrorCode:
    def __init__(self, field_name, value):
        self.field_name = field_name
        setattr(self, field_name, value)

    def WhichOneof(self, _):
        return self.field_name


class FakeFailureError:
    def __init__(self, field_name, value):
        self.error_code = FakeErrorCode(field_name, value)


class FakeFailure:
    def __init__(self, field_name, value):
        self.errors = [FakeFailureError(field_name, value)]


class FakeGoogleAdsError(Exception):
    def __init__(self, text, field_name, value, request_id="request-123"):
        super().__init__(text)
        self.failure = FakeFailure(field_name, value)
        self.request_id = request_id


class GoogleAdsDiagnosticsTests(unittest.TestCase):
    def assert_category(self, marker, category):
        diagnostic = classify_google_ads_error(TextError(marker))
        self.assertEqual(category, diagnostic["category"])
        self.assertTrue(diagnostic["reason"])
        self.assertTrue(diagnostic["fix"])

    def test_common_error_categories(self):
        cases = (
            ("invalid_grant", "authorization_expired"),
            ("invalid_client", "oauth_client"),
            ("DEVELOPER_TOKEN_PROHIBITED", "developer_token"),
            ("USER_PERMISSION_DENIED", "permission"),
            ("CUSTOMER_NOT_FOUND", "customer_id"),
            ("LOGIN_CUSTOMER_ID_PARAMETER_INVALID", "login_customer_id"),
            ("RESOURCE_EXHAUSTED quota", "quota"),
            ("CONFIG_MISSING required field", "config"),
        )
        for marker, category in cases:
            with self.subTest(marker=marker):
                self.assert_category(marker, category)

    def test_oauth_fallback_code_is_safe_and_available(self):
        diagnostic = classify_google_ads_error(TextError("invalid_grant"))
        self.assertEqual("INVALID_GRANT", diagnostic["code"])

    def test_google_ads_code_and_request_id_are_extracted(self):
        error = FakeGoogleAdsError(
            "developer token rejected",
            "authorization_error",
            "DEVELOPER_TOKEN_NOT_APPROVED",
        )
        diagnostic = classify_google_ads_error(error)
        self.assertEqual("developer_token", diagnostic["category"])
        self.assertEqual(
            "authorization_error:DEVELOPER_TOKEN_NOT_APPROVED",
            diagnostic["code"],
        )
        self.assertEqual("request-123", diagnostic["request_id"])

    def test_raw_exception_and_secrets_are_not_returned(self):
        secret = "secret-value-that-must-not-appear"
        diagnostic = classify_google_ads_error(
            TextError(f"invalid_client client_secret={secret} refresh_token={secret}")
        )
        displayed = " ".join(str(value) for value in diagnostic.values())
        self.assertNotIn(secret, displayed)
        self.assertNotIn("client_secret=", displayed)
        self.assertNotIn("refresh_token=", displayed)

    def test_known_failed_stage_is_reported(self):
        diagnostic = classify_google_ads_error(
            TextError("CUSTOMER_NOT_FOUND"), stage="Selected customer"
        )
        self.assertEqual("Selected customer", diagnostic["stage"])

    def test_keyword_planner_permission_runtime_diagnostic(self):
        error = FakeGoogleAdsError(
            "USER_PERMISSION_DENIED",
            "authorization_error",
            "USER_PERMISSION_DENIED",
        )
        message = format_runtime_google_ads_diagnostic(
            error,
            "Fill Search Volume",
            "229-213-0719",
            "1234567890",
            "AppData",
        )
        self.assertIn("Error category: permission", message)
        self.assertIn("Technical error code: authorization_error:USER_PERMISSION_DENIED", message)
        self.assertIn("Failed stage: Keyword Planner request", message)
        self.assertNotIn("customer_id/login_customer_id is wrong", message)

    def test_invalid_login_customer_id_format_category(self):
        diagnostic = classify_google_ads_error(
            TextError("Login Customer ID must contain exactly 10 digits")
        )
        self.assertEqual("login_customer_id", diagnostic["category"])

    def test_permission_code_wins_over_login_customer_id_text(self):
        diagnostic = classify_google_ads_error(
            TextError("authorization_error:USER_PERMISSION_DENIED login_customer_id")
        )
        self.assertEqual("permission", diagnostic["category"])

    def test_old_generic_runtime_message_was_removed(self):
        gui_source = Path(__file__).with_name("gui.py").read_text(encoding="utf-8")
        self.assertNotIn("Google Ads permission problem: the Google account may not have", gui_source)

    def test_arbitrary_stage_text_is_not_displayed(self):
        diagnostic = classify_google_ads_error(
            TextError("failure"), stage="refresh_token=secret-value"
        )
        self.assertEqual("Not available", diagnostic["stage"])
        self.assertNotIn("secret-value", " ".join(str(value) for value in diagnostic.values()))


if __name__ == "__main__":
    unittest.main()
