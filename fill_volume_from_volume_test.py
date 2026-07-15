import time
from collections import defaultdict

import gspread
from google.oauth2.service_account import Credentials
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

from config import (
    SPREADSHEET_NAME,
    SPREADSHEET_ID,
    SERVICE_ACCOUNT_FILE,
    GOOGLE_ADS_CONFIG_FILE,
    CUSTOMER_ID,
    GEO_TARGETS,
    LANGUAGES,
)

VOLUME_TEST_SHEET = "Volume_Test"

COUNTRY = "Egypt"
LANGUAGE = "Arabic"

# مهم: أول تجربة على 20 كلمة فقط
MAX_READY_ROWS_TO_PROCESS = 1000

# خليه 100 أو 200. لا تبدأ برقم كبير.
BATCH_SIZE = 100

# لو Google لم يرجع نتيجة للكلمة، نكتب إيه؟
NOT_FOUND_VALUE = "NOT_FOUND"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def get_sheet_client():
    credentials = Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE,
        scopes=SCOPES,
    )
    return gspread.authorize(credentials)


def get_ads_client():
    return GoogleAdsClient.load_from_storage(GOOGLE_ADS_CONFIG_FILE)


def normalize_keyword(text):
    return str(text).strip().lower()


def chunk_list(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def get_historical_metrics(ads_client, keywords):
    service = ads_client.get_service("KeywordPlanIdeaService")

    request = ads_client.get_type("GenerateKeywordHistoricalMetricsRequest")
    request.customer_id = CUSTOMER_ID
    request.keywords.extend(keywords)

    request.geo_target_constants.append(
        GEO_TARGETS.get(COUNTRY, GEO_TARGETS["Egypt"])
    )

    request.language = LANGUAGES.get(
        LANGUAGE, LANGUAGES["Arabic"]
    )

    request.keyword_plan_network = (
        ads_client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    )

    response = service.generate_keyword_historical_metrics(request=request)

    results = {}

    for item in response.results:
        keyword_key = normalize_keyword(item.text)
        metrics = item.keyword_metrics

        results[keyword_key] = metrics.avg_monthly_searches

    return results


def main():
    print("Opening Google Sheet...")

    sheet_client = get_sheet_client()
    ads_client = get_ads_client()

    spreadsheet = sheet_client.open_by_key(SPREADSHEET_ID)

    volume_sheet = spreadsheet.worksheet(VOLUME_TEST_SHEET)

    rows = volume_sheet.get_all_records()

    ready_rows = []

    for row in rows:
        status = str(row.get("status", "")).strip().upper()
        keyword = str(row.get("keyword", "")).strip()
        source_sheet = str(row.get("source_sheet", "")).strip()
        volume_cell = str(row.get("volume_cell", "")).strip()

        if status != "READY":
            continue

        if not keyword or not source_sheet or not volume_cell:
            continue

        ready_rows.append({
            "source_sheet": source_sheet,
            "keyword": keyword,
            "volume_cell": volume_cell,
            "product_name": row.get("product_name", ""),
        })

        if len(ready_rows) >= MAX_READY_ROWS_TO_PROCESS:
            break

    print(f"READY rows selected: {len(ready_rows)}")

    if not ready_rows:
        print("No READY rows found ✅")
        return

    unique_keywords = []
    seen = set()

    for item in ready_rows:
        keyword_key = normalize_keyword(item["keyword"])

        if keyword_key not in seen:
            seen.add(keyword_key)
            unique_keywords.append(item["keyword"])

    print(f"Unique keywords to fetch: {len(unique_keywords)}")

    all_metrics = {}

    try:
        for batch_number, batch in enumerate(chunk_list(unique_keywords, BATCH_SIZE), start=1):
            print(f"Fetching batch {batch_number} | keywords: {len(batch)}")

            batch_metrics = get_historical_metrics(ads_client, batch)
            all_metrics.update(batch_metrics)

            time.sleep(1)

    except GoogleAdsException as ex:
        print("Google Ads API error ❌")
        print("Request ID:", ex.request_id)
        print("Status:", ex.error.code().name)

        for error in ex.failure.errors:
            print("Error message:", error.message)

        return

    updates_by_sheet = defaultdict(list)

    for item in ready_rows:
        keyword_key = normalize_keyword(item["keyword"])

        volume = all_metrics.get(keyword_key)

        if volume is None or volume == "":
            volume = 0

        updates_by_sheet[item["source_sheet"]].append({
            "range": item["volume_cell"],
            "values": [[volume]],
        })

        print(f'{item["keyword"]} -> {volume} -> {item["source_sheet"]}!{item["volume_cell"]}')
    total_updates = 0

    for source_sheet_name, updates in updates_by_sheet.items():
        source_worksheet = spreadsheet.worksheet(source_sheet_name)

        source_worksheet.batch_update(
            updates,
            value_input_option="USER_ENTERED",
        )

        total_updates += len(updates)

    print("Done ✅")
    print(f"Updated original cells: {total_updates}")
    print("راجع صفحة كلمات المفتاحية للمنتجات وشوف أول 20 خانة ناقصة اتملت ولا لا.")


if __name__ == "__main__":
    main()