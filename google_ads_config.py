"""Safe reading and writing for the official Google Ads YAML config."""

import logging
import re
from pathlib import Path

import yaml


LOGGER = logging.getLogger(__name__)
OFFICIAL_FIELDS = (
    "developer_token",
    "client_id",
    "client_secret",
    "refresh_token",
    "login_customer_id",
    "use_proto_plus",
)


class _QuotedString(str):
    """A string that PyYAML must emit with double quotes."""


class _ConfigDumper(yaml.SafeDumper):
    pass


_ConfigDumper.add_representer(
    _QuotedString,
    lambda dumper, value: dumper.represent_scalar(
        "tag:yaml.org,2002:str", value, style='"'
    ),
)


def normalize_login_customer_id(value):
    """Return a ten-digit login customer ID, or None for an empty value."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"none", "null"}:
        return None
    if text.lower().startswith("customers/"):
        text = text[len("customers/"):]
    normalized = re.sub(r"[-\s]", "", text)
    if not normalized.isdigit() or len(normalized) != 10:
        raise ValueError(
            "Login Customer ID must contain exactly 10 digits "
            "(for example: 229-213-0719)."
        )
    return normalized


def normalize_google_ads_config(values):
    """Keep only fields supported by GoogleAdsClient and normalize the login ID."""
    if not isinstance(values, dict):
        raise ValueError("Google Ads config must be a YAML mapping.")
    normalized = {
        key: values[key]
        for key in OFFICIAL_FIELDS
        if key in values and key != "login_customer_id"
    }
    login_customer_id = normalize_login_customer_id(values.get("login_customer_id"))
    if login_customer_id:
        normalized["login_customer_id"] = _QuotedString(login_customer_id)
    return normalized


def load_google_ads_config(path):
    """Load and normalize a Google Ads YAML file without changing it."""
    path = Path(path)
    values = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    normalized = normalize_google_ads_config(values)
    login_present = "login_customer_id" in normalized
    LOGGER.info(
        "Active Google Ads config path: %s; login_customer_id present and valid: %s",
        path,
        login_present,
    )
    return normalized


def save_google_ads_config(path, values):
    """Write a sanitized official Google Ads YAML file."""
    path = Path(path)
    normalized = normalize_google_ads_config(values)
    path.write_text(
        yaml.dump(normalized, Dumper=_ConfigDumper, sort_keys=False),
        encoding="utf-8",
    )
    LOGGER.info(
        "Active Google Ads config path: %s; login_customer_id present and valid: %s",
        path,
        "login_customer_id" in normalized,
    )
    return normalized
