"""Safely expose the non-secret service-account email only."""

import json
from pathlib import Path

from app_paths import get_app_data_service_account_path


def get_service_account_email(path=None):
    """Return only client_email; never expose other service-account fields."""
    service_account_path = Path(path) if path is not None else get_app_data_service_account_path()
    try:
        values = json.loads(service_account_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return ""
    if not isinstance(values, dict):
        return ""
    email = values.get("client_email")
    return str(email).strip() if isinstance(email, str) else ""
