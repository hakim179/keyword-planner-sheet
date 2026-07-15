"""Application data paths used by the modern GUI."""

import os
from pathlib import Path


APP_NAME = "Keyword Planner Sheet"


def get_app_data_dir():
    base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_app_data_google_ads_yaml_path():
    """Return the permanent per-user Google Ads configuration path."""
    return get_app_data_dir() / "google-ads.yaml"


def get_app_data_service_account_path():
    """Return the permanent per-user Google Sheets credential path."""
    return get_app_data_dir() / "service-account.json"


def get_service_account_path():
    """Return AppData credentials, or a local file only in explicit dev mode."""
    app_data_path = get_app_data_service_account_path()
    if app_data_path.exists():
        return app_data_path
    local_path = Path(__file__).resolve().parent / "service-account.json"
    if os.environ.get("KEYWORD_PLANNER_DEV_MODE") == "1" and local_path.exists():
        return local_path
    return app_data_path


def get_settings_path():
    """Settings are always user data and never belong in the project folder."""
    return get_app_data_dir() / "settings.json"


def get_google_ads_yaml_path():
    """Return AppData config, or the local file only in explicit dev mode."""
    app_data_path = get_app_data_google_ads_yaml_path()
    if app_data_path.exists():
        return app_data_path

    dev_mode = os.environ.get("KEYWORD_PLANNER_DEV_MODE") == "1"
    local_path = Path(__file__).resolve().parent / "google-ads.yaml"
    if dev_mode and local_path.exists():
        return local_path
    return app_data_path


def get_google_ads_config_source():
    """Return a safe, human-readable description without exposing secrets."""
    path = get_google_ads_yaml_path()
    app_data_path = get_app_data_google_ads_yaml_path()
    return "AppData" if path == app_data_path else "Local development fallback"
