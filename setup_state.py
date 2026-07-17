"""Validate whether first-run setup is complete without exposing credentials."""

import json

from app_paths import (
    get_app_data_google_ads_yaml_path,
    get_app_data_service_account_path,
    get_settings_path,
)
from google_ads_config import load_google_ads_config
from google_ads_oauth import is_valid_refresh_token


SETUP_INCOMPLETE_MESSAGE = "Setup is incomplete. Open First Run Setup Wizard."


def _valid_service_account(path):
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        return bool(
            values.get("type") == "service_account"
            and str(values.get("client_email") or "").strip()
            and str(values.get("private_key") or "").strip()
        )
    except (OSError, ValueError, AttributeError):
        return False


def _valid_google_ads(path):
    try:
        values = load_google_ads_config(path)
        required = ("developer_token", "client_id", "client_secret", "refresh_token")
        return all(str(values.get(key) or "").strip() for key in required) and is_valid_refresh_token(
            values.get("refresh_token")
        )
    except (OSError, ValueError, AttributeError):
        return False


def setup_status(require_flag=True):
    """Return completion and safe reason labels; never return credential values."""
    service_path = get_app_data_service_account_path()
    ads_path = get_app_data_google_ads_yaml_path()
    settings_path = get_settings_path()
    reasons = []

    if not _valid_service_account(service_path):
        reasons.append("service-account.json missing or invalid")
    if not _valid_google_ads(ads_path):
        reasons.append("google-ads.yaml missing or invalid")
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        customer_id = str(settings.get("customer_id") or "").replace("-", "").replace(" ", "")
        if not customer_id.isdigit() or len(customer_id) != 10:
            reasons.append("Customer ID missing or invalid")
        if require_flag and settings.get("setup_complete") is not True:
            reasons.append("setup_complete flag missing or false")
    except (OSError, ValueError, AttributeError):
        reasons.append("settings.json missing or invalid")
    return not reasons, tuple(reasons)


def is_setup_complete():
    return setup_status()[0]


def setup_prerequisites_complete():
    return setup_status(require_flag=False)[0]
