"""Safe Google Ads client creation and non-sensitive startup diagnostics."""

import importlib.metadata
import importlib.util
import logging
import re
import sys

from google.ads.googleads.client import GoogleAdsClient
from app_paths import get_app_data_dir, get_app_data_google_ads_yaml_path


LOGGER = logging.getLogger(__name__)
GOOGLE_ADS_API_VERSION = "v24"
SELECTED_API_VERSION = GOOGLE_ADS_API_VERSION
SERVICE_MODULES = (
    "google.ads.googleads.v24.services.services.customer_service.client",
    "google.ads.googleads.v24.services.services.keyword_plan_idea_service.client",
)


def configure_safe_logging():
    """Create a local AppData log for non-sensitive packaged diagnostics."""
    root = logging.getLogger()
    log_path = get_app_data_dir() / "application.log"
    if not any(getattr(handler, "baseFilename", None) == str(log_path) for handler in root.handlers):
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
        root.setLevel(logging.INFO)


def package_version():
    try:
        return importlib.metadata.version("google-ads")
    except importlib.metadata.PackageNotFoundError:
        return "not installed"


def log_runtime_diagnostic():
    mode = "packaged" if getattr(sys, "frozen", False) else "development"
    LOGGER.info(
        "Google Ads runtime: package=%s; API=%s; mode=%s",
        package_version(),
        SELECTED_API_VERSION,
        mode,
    )
    for module_name in SERVICE_MODULES:
        LOGGER.info(
            "Google Ads packaged module: name=%s; find_spec=%s",
            module_name,
            bool(importlib.util.find_spec(module_name)),
        )


def load_client(path):
    """Let the installed library select its own supported API version."""
    return GoogleAdsClient.load_from_storage(str(path), version=GOOGLE_ADS_API_VERSION)


def load_appdata_client():
    """Load Google Ads only from the permanent AppData configuration."""
    return GoogleAdsClient.load_from_storage(
        str(get_app_data_google_ads_yaml_path()), version=GOOGLE_ADS_API_VERSION
    )


def service_availability():
    """Check packaged service modules without loading credentials or using the network."""
    from google.auth.credentials import AnonymousCredentials

    client = GoogleAdsClient(
        AnonymousCredentials(), "self-test-only", version=GOOGLE_ADS_API_VERSION
    )
    results = {}
    for service_name in ("CustomerService", "KeywordPlanIdeaService"):
        try:
            client.get_service(service_name)
            results[service_name] = "available"
        except Exception as error:
            results[service_name] = "unavailable"
            results[f"{service_name}Error"] = safe_exception_details(
                f"Load {service_name}", error
            )
    results["frozen"] = bool(getattr(sys, "frozen", False))
    results["executable"] = sys.executable
    results["google_ads_version"] = package_version()
    results["api_version"] = GOOGLE_ADS_API_VERSION
    results["module_specs"] = {
        name: bool(importlib.util.find_spec(name)) for name in SERVICE_MODULES
    }
    return results


def list_accessible_customers():
    """Return the client and accessible-customer response from one shared path."""
    client = load_appdata_client()
    service = client.get_service("CustomerService")
    response = service.list_accessible_customers()
    return client, response


def safe_exception_details(operation, error):
    """Return useful packaged diagnostics with common secret forms redacted."""
    message = str(error).replace("\r", " ").replace("\n", " ")[:500]
    message = re.sub(
        r"(?i)(developer_token|client_secret|refresh_token|private_key)\s*[:=]\s*[^,; ]+",
        r"\1=[REDACTED]",
        message,
    )
    return {
        "operation": str(operation),
        "exception_type": f"{type(error).__module__}.{type(error).__name__}",
        "message": message or "No safe exception message was provided.",
    }
