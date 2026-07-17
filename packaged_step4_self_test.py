"""Opt-in packaged Step 4 verification with strictly non-sensitive output."""

import json
from pathlib import Path

import gspread
from google.oauth2.service_account import Credentials

from app_paths import get_app_data_service_account_path, get_settings_path
from google_ads_runtime import list_accessible_customers, safe_exception_details


SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
)


def run(output_path):
    result = {
        "sheets": "not tested",
        "ads": "not tested",
        "keyword_planner": "not tested",
        "accessible_accounts": 0,
    }
    settings = {}
    try:
        settings = json.loads(get_settings_path().read_text(encoding="utf-8"))
        spreadsheet_id = str(settings.get("spreadsheet_id") or "").strip()
        if not spreadsheet_id:
            raise ValueError("Spreadsheet ID is missing.")
        credentials = Credentials.from_service_account_file(
            str(get_app_data_service_account_path()), scopes=SCOPES
        )
        gspread.authorize(credentials).open_by_key(
            spreadsheet_id.split("/d/")[-1].split("/")[0] if "/d/" in spreadsheet_id else spreadsheet_id
        )
        result["sheets"] = "connected"
    except Exception as error:
        result["sheets"] = "error"
        result["sheets_error"] = safe_exception_details("Test Google Sheets", error)

    try:
        client, response = list_accessible_customers()
        result["ads"] = "connected"
        result["accessible_accounts"] = len(response.resource_names)
    except Exception as error:
        result["ads"] = "error"
        result["ads_error"] = safe_exception_details("List accessible Google Ads customers", error)

    if result["ads"] == "connected":
        try:
            customer_id = "".join(
                character for character in str(settings.get("customer_id") or "")
                if character.isdigit()
            )
            if not customer_id:
                raise ValueError("Customer ID is missing.")
            service = client.get_service("KeywordPlanIdeaService")
            request = client.get_type("GenerateKeywordIdeasRequest")
            request.customer_id = customer_id
            request.keyword_seed.keywords.append("test")
            request.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
            service.generate_keyword_ideas(request=request)
            result["keyword_planner"] = "connected"
        except Exception as error:
            result["keyword_planner"] = "error"
            result["keyword_planner_error"] = safe_exception_details(
                "Test Keyword Planner request", error
            )

    Path(output_path).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
