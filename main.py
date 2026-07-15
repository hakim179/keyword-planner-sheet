import uuid
from datetime import datetime

import gspread
from google.oauth2.service_account import Credentials
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

from config import (
    SPREADSHEET_NAME,
    SERVICE_ACCOUNT_FILE,
    GOOGLE_ADS_CONFIG_FILE,
    INPUT_SHEET,
    RESULTS_SHEET,
    LOGS_SHEET,
    CUSTOMER_ID,
    GEO_TARGETS,
    LANGUAGES,
)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_sheet_client():
    credentials = Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE,
        scopes=SCOPES,
    )
    return gspread.authorize(credentials)


def get_ads_client():
    return GoogleAdsClient.load_from_storage(GOOGLE_ADS_CONFIG_FILE)


def micros_to_currency(value):
    if value is None:
        return ""
    return round(value / 1_000_000, 2)


def get_keyword_ideas(client, seed_keyword, country, language, max_results):
    keyword_plan_idea_service = client.get_service("KeywordPlanIdeaService")

    geo_target = GEO_TARGETS.get(country, GEO_TARGETS["Egypt"])
    language_constant = LANGUAGES.get(language, LANGUAGES["Arabic"])

    request = client.get_type("GenerateKeywordIdeasRequest")
    request.customer_id = CUSTOMER_ID
    request.language = language_constant
    request.geo_target_constants.append(geo_target)
    request.include_adult_keywords = False
    request.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    request.keyword_seed.keywords.append(seed_keyword)

    response = keyword_plan_idea_service.generate_keyword_ideas(request=request)

    ideas = []

    for idea in response:
        metrics = idea.keyword_idea_metrics

        ideas.append({
            "keyword": idea.text,
            "avg_monthly_searches": metrics.avg_monthly_searches,
            "competition": metrics.competition.name,
            "competition_index": metrics.competition_index,
            "low_top_page_bid": micros_to_currency(metrics.low_top_of_page_bid_micros),
            "high_top_page_bid": micros_to_currency(metrics.high_top_of_page_bid_micros),
        })

        if len(ideas) >= max_results:
            break

    return ideas


def main():
    run_id = str(uuid.uuid4())[:8]
    started_at = now_text()

    rows_processed = 0
    rows_written = 0
    error_message = ""

    try:
        sheet_client = get_sheet_client()
        ads_client = get_ads_client()

        spreadsheet = sheet_client.open(SPREADSHEET_NAME)

        input_sheet = spreadsheet.worksheet(INPUT_SHEET)
        results_sheet = spreadsheet.worksheet(RESULTS_SHEET)
        logs_sheet = spreadsheet.worksheet(LOGS_SHEET)

        input_rows = input_sheet.get_all_records()

        print("Rows found:", len(input_rows))

        output_rows = []

        for row_index, row in enumerate(input_rows, start=2):
            status = str(row.get("status", "")).strip().upper()

            if status != "READY":
                continue

            family_id = row.get("family_id", "")
            family_name = row.get("family_name", "")
            seed_keyword = row.get("seed_keyword", "")
            country = row.get("country", "Egypt")
            language = row.get("language", "Arabic")

            try:
                max_results = int(row.get("max_results", 50))
            except ValueError:
                max_results = 50

            if not seed_keyword:
                input_sheet.update_cell(row_index, 8, "ERROR: EMPTY SEED")
                continue

            print(f"Fetching ideas for: {seed_keyword}")

            try:
                ideas = get_keyword_ideas(
                    ads_client,
                    seed_keyword,
                    country,
                    language,
                    max_results,
                )

                for idea in ideas:
                    output_rows.append([
                        run_id,
                        family_id,
                        family_name,
                        seed_keyword,
                        idea["keyword"],
                        idea["avg_monthly_searches"],
                        idea["competition"],
                        idea["competition_index"],
                        idea["low_top_page_bid"],
                        idea["high_top_page_bid"],
                        country,
                        language,
                        now_text(),
                    ])

                rows_processed += 1
                rows_written += len(ideas)

                input_sheet.update_cell(row_index, 8, "DONE")

            except GoogleAdsException as ex:
                error_text = f"Google Ads API error: {ex.error.code().name}"
                print(error_text)

                for error in ex.failure.errors:
                    print(error.message)
                    error_text += f" | {error.message}"

                input_sheet.update_cell(row_index, 8, "ERROR")

            except Exception as e:
                error_text = str(e)
                print("Row error:", error_text)
                input_sheet.update_cell(row_index, 8, "ERROR")

        if output_rows:
            results_sheet.append_rows(
                output_rows,
                value_input_option="USER_ENTERED",
            )

        finished_at = now_text()

        logs_sheet.append_row([
            run_id,
            started_at,
            finished_at,
            len(input_rows),
            rows_processed,
            rows_written,
            "SUCCESS",
            error_message,
        ])

        print("Done ✅")
        print("Rows processed:", rows_processed)
        print("Rows written:", rows_written)

    except Exception as e:
        finished_at = now_text()
        error_message = str(e)

        print("FAILED ❌")
        print(error_message)

        try:
            sheet_client = get_sheet_client()
            spreadsheet = sheet_client.open(SPREADSHEET_NAME)
            logs_sheet = spreadsheet.worksheet(LOGS_SHEET)

            logs_sheet.append_row([
                run_id,
                started_at,
                finished_at,
                0,
                rows_processed,
                rows_written,
                "FAILED",
                error_message,
            ])
        except Exception:
            pass


if __name__ == "__main__":
    main()