"""Safe, reusable Google Ads installed-app OAuth flow."""

import re
import shutil
from pathlib import Path

import yaml
from google_auth_oauthlib.flow import InstalledAppFlow

from app_paths import get_google_ads_yaml_path


ADS_SCOPE = "https://www.googleapis.com/auth/adwords"


class MissingOAuthClientCredentials(ValueError):
    """Raised when the local configuration has no OAuth client credentials."""


class NoNewRefreshToken(RuntimeError):
    """Raised when Google returns no replacement refresh token."""


INVALID_REFRESH_TOKENS = {"", "invalid-test-token", "test", "none", "null"}


def is_valid_refresh_token(token):
    return str(token or "").strip().lower() not in INVALID_REFRESH_TOKENS


def _log(callback, message):
    if callback:
        callback(message)


def _replace_refresh_token(text, token):
    """Replace only refresh_token while retaining the rest of the YAML text."""
    # A quoted YAML scalar avoids parser ambiguity without adding document
    # markers or ever exposing the value to output/logging.
    safe_value = "'" + str(token).replace("'", "''") + "'"
    pattern = re.compile(r"(?m)^(\s*refresh_token\s*:\s*).*$")
    if pattern.search(text):
        return pattern.sub(lambda match: match.group(1) + safe_value, text, count=1)
    suffix = "" if text.endswith("\n") or not text else "\n"
    return text + suffix + f"refresh_token: {safe_value}\n"


def reauthorize_google_ads(parent_window=None, log_callback=None):
    """Open Google OAuth and update only the saved refresh token.

    ``parent_window`` is accepted so GUI callers can use one stable API.  The
    browser-based flow itself does not need direct access to the window.
    """
    del parent_window
    path = Path(get_google_ads_yaml_path())
    try:
        if not path.exists():
            raise MissingOAuthClientCredentials(
                "OAuth client credentials are missing. Open Setup Wizard and "
                "enter Client ID and Client Secret first."
            )

        original = path.read_text(encoding="utf-8")
        values = yaml.safe_load(original) or {}
        client_id = str(values.get("client_id") or "").strip()
        client_secret = str(values.get("client_secret") or "").strip()
        if not client_id or not client_secret:
            raise MissingOAuthClientCredentials(
                "OAuth client credentials are missing. Open Setup Wizard and "
                "enter Client ID and Client Secret first."
            )

        client_config = {
            "installed": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        }
        _log(log_callback, "Opening browser for Google Ads authorization...")
        flow = InstalledAppFlow.from_client_config(client_config, scopes=[ADS_SCOPE])
        _log(log_callback, "Waiting for Google authorization...")
        credentials = flow.run_local_server(
            port=0,
            access_type="offline",
            prompt="consent",
            include_granted_scopes="true",
            open_browser=True,
        )
        if not credentials or not is_valid_refresh_token(credentials.refresh_token):
            _log(log_callback, "Old refresh token preserved because no new refresh token was returned.")
            raise NoNewRefreshToken(
                "Google did not return a new refresh token. The old token was preserved. "
                "Try reconnecting again with consent."
            )

        _log(log_callback, "Saving new authorization...")
        shutil.copy2(path, path.with_name(path.name + ".bak"))
        updated = _replace_refresh_token(original, credentials.refresh_token)
        path.write_text(updated, encoding="utf-8")
        saved_values = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not is_valid_refresh_token(saved_values.get("refresh_token")):
            shutil.copy2(path.with_name(path.name + ".bak"), path)
            raise ValueError("Saved refresh token failed validation.")
        _log(log_callback, "Refresh token updated successfully.")
        return True
    except (MissingOAuthClientCredentials, NoNewRefreshToken):
        raise
    except Exception:
        _log(log_callback, "Google Ads re-authorization failed.")
        return False
