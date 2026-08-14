import re
import threading
from collections import defaultdict
from pathlib import Path
from tkinter import BOTH, END, LEFT, RIGHT, X, StringVar, Tk, messagebox
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import gspread
from gspread.exceptions import APIError, SpreadsheetNotFound, WorksheetNotFound
from google.ads.googleads.errors import GoogleAdsException
from google.oauth2.service_account import Credentials

from google_ads_diagnostics import format_runtime_google_ads_diagnostic
from google_ads_runtime import load_client
from google_ads_resilience import call_with_retry
from google_ads_targeting import TARGETING
from google_sheets_tabs import resolve_worksheet

from config import (
    CUSTOMER_ID,
    GEO_TARGETS,
    GOOGLE_ADS_CONFIG_FILE,
    LANGUAGES,
    SERVICE_ACCOUNT_FILE,
    SPREADSHEET_ID,
)


SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

DEFAULT_CONTROL_SHEET = "Volume_Test"
DEFAULT_COUNTRY = "Egypt"
DEFAULT_LANGUAGE = "Arabic"
DEFAULT_BATCH_SIZE = "100"

SECRET_KEYS = [
    "developer_token",
    "refresh_token",
    "client_secret",
    "private_key",
]


def sanitize_text(text):
    safe_text = str(text)

    for key in SECRET_KEYS:
        safe_text = re.sub(
            rf"({re.escape(key)}\s*[:=]\s*)[^\s,]+",
            rf"\1[REDACTED]",
            safe_text,
            flags=re.IGNORECASE,
        )
        safe_text = re.sub(
            rf'("{re.escape(key)}"\s*:\s*")[^"]+(")',
            rf'\1[REDACTED]\2',
            safe_text,
            flags=re.IGNORECASE,
        )

    safe_text = re.sub(
        r"-----BEGIN PRIVATE KEY-----.*?-----END PRIVATE KEY-----",
        "[REDACTED PRIVATE KEY]",
        safe_text,
        flags=re.DOTALL,
    )

    return safe_text


def short_message(text, max_length=350):
    one_line = " ".join(str(text).split())
    if len(one_line) <= max_length:
        return one_line
    return one_line[:max_length].rstrip() + "..."


def exception_search_text(error):
    parts = [type(error).__name__, str(error)]

    if isinstance(error, GoogleAdsException):
        try:
            parts.append(error.error.code().name)
        except Exception:
            pass

        try:
            for item in error.failure.errors:
                parts.append(item.message)
                parts.append(str(item.error_code))
        except Exception:
            pass

    if isinstance(error, APIError):
        try:
            parts.append(error.response.text)
        except Exception:
            pass

    return sanitize_text(" ".join(parts))


def diagnostic_message(error, area=None):
    text = exception_search_text(error)
    lower_text = text.lower()

    if isinstance(error, ValueError):
        return sanitize_text(str(error))

    if isinstance(error, FileNotFoundError) and str(error).startswith("Missing "):
        return sanitize_text(str(error))

    if isinstance(error, WorksheetNotFound):
        return (
            "Google Sheet tab not found. Click Load Sheets and choose the tab "
            "from the dropdown. Check exact sheet/tab name."
        )

    if "invalid_grant" in lower_text or "refresherror" in lower_text:
        return (
            "Google Ads OAuth token problem: refresh_token is invalid or "
            "expired. Run python generate_refresh_token.py, copy the new "
            "refresh token into google-ads.yaml, then test again with python "
            "test_ads_connection.py."
        )

    if (
        "bad request" in lower_text
        and ("credentials.refresh" in lower_text or area == "ads")
    ):
        return (
            "Google Ads OAuth token problem: refresh_token is invalid or "
            "expired. Run python generate_refresh_token.py, copy the new "
            "refresh token into google-ads.yaml, then test again with python "
            "test_ads_connection.py."
        )

    if "invalid_client" in lower_text:
        return (
            "Google Ads OAuth client problem: client_id/client_secret in "
            "google-ads.yaml may not match oauth-client.json. Make sure the "
            "refresh token was generated using the same OAuth client."
        )

    if (
        "developer_token_not_approved" in lower_text
        or "developer_token_prohibited" in lower_text
        or "developer token" in lower_text
    ):
        return (
            "Google Ads developer token problem: check that the developer "
            "token is active and approved in Google Ads API Center."
        )

    if (
        "resource_exhausted" in lower_text
        or "quota" in lower_text
        or "rate limit" in lower_text
    ):
        return (
            "Google Ads quota/rate limit problem: reduce batch size or wait "
            "before running again."
        )

    if isinstance(error, SpreadsheetNotFound) or (
        area == "sheets"
        and (
            "spreadsheetnotfound" in lower_text
            or "404" in lower_text
            or "requested entity was not found" in lower_text
        )
    ):
        return (
            "Spreadsheet not found. Check Spreadsheet ID/URL and make sure "
            "the service account has access."
        )

    if area == "sheets" and (
        "403" in lower_text
        or "permission_denied" in lower_text
        or "the caller does not have permission" in lower_text
    ):
        return (
            "Google Sheets permission problem: share the Google Sheet with "
            "the service account email from service-account.json as Editor."
        )

    unknown_message = sanitize_text(str(error)) or type(error).__name__

    return (
        "Unknown error occurred\n"
        f"Type: {type(error).__name__}\n"
        f"Message: {short_message(unknown_message)}"
    )


def require_file(file_name):
    path = Path(file_name)
    if path.exists():
        return

    if file_name == GOOGLE_ADS_CONFIG_FILE:
        raise FileNotFoundError("Missing google-ads.yaml in the project folder.")
    if file_name == SERVICE_ACCOUNT_FILE:
        raise FileNotFoundError(
            "Missing service-account.json in the project folder."
        )
    if file_name == "oauth-client.json":
        raise FileNotFoundError("Missing oauth-client.json in the project folder.")

    raise FileNotFoundError(f"Missing {file_name} in the project folder.")


def parse_spreadsheet_id(value):
    cleaned = str(value).strip()
    if not cleaned:
        raise ValueError("Spreadsheet ID/URL is empty. Enter a Spreadsheet ID or URL.")

    match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", cleaned)
    if match:
        return match.group(1)

    cleaned = cleaned.split("?")[0].strip("/")
    if "/" in cleaned:
        raise ValueError("Spreadsheet ID/URL is invalid. Paste the full Google Sheet URL or the ID only.")

    return cleaned


def validate_rows(start_text, end_text):
    try:
        start_row = int(str(start_text).strip())
    except ValueError as exc:
        raise ValueError("Start row must be a number.") from exc

    if start_row < 2:
        raise ValueError("Start row must be 2 or higher because row 1 contains headers.")

    end_clean = str(end_text).strip()
    if not end_clean:
        return start_row, None

    try:
        end_row = int(end_clean)
    except ValueError as exc:
        raise ValueError("End row must be a number or left empty.") from exc

    if end_row < start_row:
        raise ValueError("End row must be greater than or equal to Start row.")

    return start_row, end_row


def validate_batch_size(batch_text):
    try:
        batch_size = int(str(batch_text).strip())
    except ValueError as exc:
        raise ValueError("Batch size must be a number.") from exc

    if batch_size < 1:
        raise ValueError("Batch size must be at least 1.")

    return batch_size


def parse_column_pairs(value):
    cleaned = str(value).strip()
    if not cleaned:
        raise ValueError(
            "Column pairs are empty. Use format keyword_column:volume_cell_column."
        )

    pairs = []
    for raw_pair in cleaned.split(","):
        pair_text = raw_pair.strip()
        if not pair_text:
            continue

        if ":" in pair_text:
            left, right = pair_text.split(":", 1)
        elif "->" in pair_text:
            left, right = pair_text.split("->", 1)
        else:
            raise ValueError(
                "Invalid column pair. Use format keyword_column:volume_cell_column."
            )

        keyword_column = left.strip()
        volume_cell_column = right.strip()

        if not keyword_column or not volume_cell_column:
            raise ValueError(
                "Invalid column pair. Both sides must have a column name."
            )

        pairs.append((keyword_column, volume_cell_column))

    if not pairs:
        raise ValueError(
            "Column pairs are empty. Use format keyword_column:volume_cell_column."
        )

    return pairs


def normalize_keyword(text):
    return str(text).strip().lower()


def chunk_list(items, size):
    for index in range(0, len(items), size):
        yield items[index:index + size]


def get_sheet_client():
    require_file(SERVICE_ACCOUNT_FILE)
    credentials = Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE,
        scopes=SCOPES,
    )
    return gspread.authorize(credentials)


def get_ads_client():
    require_file(GOOGLE_ADS_CONFIG_FILE)
    return load_client(GOOGLE_ADS_CONFIG_FILE)


def get_historical_metrics(ads_client, keywords):
    service = ads_client.get_service("KeywordPlanIdeaService")

    request = ads_client.get_type("GenerateKeywordHistoricalMetricsRequest")
    request.customer_id = CUSTOMER_ID
    request.keywords.extend(keywords)
    request.geo_target_constants.append(TARGETING.resolve_country(DEFAULT_COUNTRY))
    request.language = TARGETING.resolve_language(DEFAULT_LANGUAGE)
    request.keyword_plan_network = (
        ads_client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    )

    response = call_with_retry(
        lambda timeout: service.generate_keyword_historical_metrics(
            request=request, timeout=timeout
        )
    )

    results = {}
    for item in response.results:
        results[normalize_keyword(item.text)] = item.keyword_metrics.avg_monthly_searches

    return results


class KeywordPlannerGui:
    def __init__(self, root):
        self.root = root
        self.root.title("Keyword Planner Sheet")
        self.root.geometry("900x680")

        self.spreadsheet_var = StringVar(value=SPREADSHEET_ID)
        self.sheet_var = StringVar(value=DEFAULT_CONTROL_SHEET)
        self.start_row_var = StringVar(value="2")
        self.end_row_var = StringVar(value="")
        self.status_column_var = StringVar(value="status")
        self.source_sheet_column_var = StringVar(value="source_sheet")
        self.column_pairs_var = StringVar(value="keyword:volume_cell")
        self.batch_size_var = StringVar(value=DEFAULT_BATCH_SIZE)

        self.buttons = []
        self.build_ui()

    def build_ui(self):
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=BOTH, expand=True)

        top_row = ttk.Frame(container)
        top_row.pack(fill=X, pady=(0, 8))
        ttk.Label(top_row, text="Spreadsheet ID/URL").pack(side=LEFT)
        ttk.Entry(top_row, textvariable=self.spreadsheet_var).pack(
            side=LEFT,
            fill=X,
            expand=True,
            padx=8,
        )

        sheet_row = ttk.Frame(container)
        sheet_row.pack(fill=X, pady=4)
        ttk.Label(sheet_row, text="Sheet tab").pack(side=LEFT)
        self.sheet_combo = ttk.Combobox(sheet_row, textvariable=self.sheet_var)
        self.sheet_combo.pack(side=LEFT, fill=X, expand=True, padx=8)
        self.add_button(sheet_row, "Load Sheets", self.load_sheets).pack(side=LEFT)

        rows_frame = ttk.LabelFrame(container, text="Run settings", padding=10)
        rows_frame.pack(fill=X, pady=8)

        self.add_labeled_entry(rows_frame, "Start row", self.start_row_var, 0, 0)
        self.add_labeled_entry(rows_frame, "End row", self.end_row_var, 0, 2)
        self.add_labeled_entry(rows_frame, "Batch size", self.batch_size_var, 0, 4)

        self.add_labeled_entry(rows_frame, "Status column", self.status_column_var, 1, 0)
        self.add_labeled_entry(
            rows_frame,
            "Source sheet column",
            self.source_sheet_column_var,
            1,
            2,
        )
        self.add_labeled_entry(rows_frame, "Column pairs", self.column_pairs_var, 1, 4)

        action_row = ttk.Frame(container)
        action_row.pack(fill=X, pady=(4, 8))
        self.add_button(action_row, "Run Volume Fill", self.run_volume_fill).pack(side=LEFT)
        self.add_button(action_row, "Test Connections", self.test_connections).pack(
            side=LEFT,
            padx=8,
        )
        self.add_button(action_row, "Troubleshooting", self.show_troubleshooting).pack(
            side=RIGHT,
        )

        ttk.Label(container, text="Log").pack(anchor="w")
        self.log_box = ScrolledText(container, height=24, wrap="word")
        self.log_box.pack(fill=BOTH, expand=True)
        self.log("Ready.")

    def add_labeled_entry(self, parent, label, variable, row, column):
        ttk.Label(parent, text=label).grid(row=row, column=column, sticky="w", padx=(0, 6), pady=4)
        entry = ttk.Entry(parent, textvariable=variable, width=24)
        entry.grid(row=row, column=column + 1, sticky="ew", padx=(0, 12), pady=4)
        parent.columnconfigure(column + 1, weight=1)
        return entry

    def add_button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=command)
        self.buttons.append(button)
        return button

    def log(self, message):
        safe_message = sanitize_text(message)

        def write():
            self.log_box.insert(END, safe_message + "\n")
            self.log_box.see(END)

        self.root.after(0, write)

    def log_error(self, error, area=None):
        self.log(diagnostic_message(error, area=area))

    def log_keyword_planner_error(self, error, workflow, ads_client=None):
        self.log(format_runtime_google_ads_diagnostic(
            error=error,
            workflow=workflow,
            customer_id=CUSTOMER_ID,
            login_customer_id=getattr(ads_client, "login_customer_id", None),
            config_source="Project google-ads.yaml",
        ))

    def set_busy(self, is_busy):
        state = "disabled" if is_busy else "normal"
        for button in self.buttons:
            button.configure(state=state)

    def run_threaded(self, title, target):
        def worker():
            self.root.after(0, lambda: self.set_busy(True))
            self.log(title)
            try:
                target()
            except Exception as error:
                self.log_error(error)
            finally:
                self.root.after(0, lambda: self.set_busy(False))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def get_validated_spreadsheet_id(self):
        return parse_spreadsheet_id(self.spreadsheet_var.get())

    def validate_sheet_selection(self):
        sheet_name = self.sheet_var.get()
        if not sheet_name:
            raise ValueError(
                "Sheet selection is empty. Click Load Sheets and choose a tab."
            )

        loaded_names = list(self.sheet_combo["values"])
        if loaded_names and sheet_name not in loaded_names:
            raise ValueError(
                "Invalid sheet selection. Click Load Sheets and choose a tab "
                "from the dropdown."
            )

        return sheet_name

    def load_sheets(self):
        try:
            spreadsheet_id = self.get_validated_spreadsheet_id()
        except Exception as error:
            self.log_error(error)
            return

        def task():
            try:
                sheet_client = get_sheet_client()
                spreadsheet = sheet_client.open_by_key(spreadsheet_id)
                worksheets = spreadsheet.worksheets()
                names = [worksheet.title for worksheet in worksheets]
                self.root.after(0, lambda: self.update_sheet_list(names))
                self.log(f"Sheets loaded successfully. Tabs found: {len(names)}")
            except Exception as error:
                self.log_error(error, area="sheets")

        self.run_threaded("Loading Google Sheet tabs...", task)

    def update_sheet_list(self, names):
        self.sheet_combo["values"] = names
        current = self.sheet_var.get()
        if names and current not in names:
            self.sheet_var.set(names[0])

    def test_connections(self):
        try:
            spreadsheet_id = self.get_validated_spreadsheet_id()
        except Exception as error:
            self.log_error(error)
            return

        def task():
            try:
                sheet_client = get_sheet_client()
                spreadsheet = sheet_client.open_by_key(spreadsheet_id)
                worksheets = spreadsheet.worksheets()
                names = [worksheet.title for worksheet in worksheets]
                self.root.after(0, lambda: self.update_sheet_list(names))
                self.log(f"Sheets connection successful. Tabs found: {len(names)}")
            except Exception as error:
                self.log_error(error, area="sheets")

            try:
                ads_client = get_ads_client()
                customer_service = ads_client.get_service("CustomerService")
                accessible_customers = customer_service.list_accessible_customers()
                customers = list(accessible_customers.resource_names)

                self.log(
                    "Google Ads connection successful. "
                    f"Accessible customers: {len(customers)}"
                )
                for customer in customers:
                    self.log(f"- {customer}")
            except Exception as error:
                self.log_error(error, area="ads")

        self.run_threaded("Testing Google Sheets and Google Ads connections...", task)

    def run_volume_fill(self):
        try:
            spreadsheet_id = self.get_validated_spreadsheet_id()
            sheet_name = self.validate_sheet_selection()
            start_row, end_row = validate_rows(
                self.start_row_var.get(),
                self.end_row_var.get(),
            )
            batch_size = validate_batch_size(self.batch_size_var.get())
            column_pairs = parse_column_pairs(self.column_pairs_var.get())

            status_column = self.status_column_var.get().strip()
            source_sheet_column = self.source_sheet_column_var.get().strip()
            if not status_column:
                raise ValueError("Status column is empty.")
            if not source_sheet_column:
                raise ValueError("Source sheet column is empty.")
        except Exception as error:
            self.log_error(error)
            return

        def task():
            try:
                sheet_client = get_sheet_client()
                spreadsheet = sheet_client.open_by_key(spreadsheet_id)
                control_sheet = resolve_worksheet(spreadsheet, sheet_name)
                headers = [header.strip() for header in control_sheet.row_values(1)]
                rows = control_sheet.get_all_records()
            except Exception as error:
                self.log_error(error, area="sheets")
                return

            try:
                ready_items = self.collect_ready_items(
                    headers,
                    rows,
                    start_row,
                    end_row,
                    status_column,
                    source_sheet_column,
                    column_pairs,
                )
            except Exception as error:
                self.log_error(error)
                return

            if not ready_items:
                self.log("No READY rows found in the selected range.")
                return

            unique_keywords = []
            seen = set()
            for item in ready_items:
                key = normalize_keyword(item["keyword"])
                if key not in seen:
                    seen.add(key)
                    unique_keywords.append(item["keyword"])

            self.log(f"READY items selected: {len(ready_items)}")
            self.log(f"Unique keywords to fetch: {len(unique_keywords)}")

            try:
                ads_client = get_ads_client()
                all_metrics = {}
                for batch_number, batch in enumerate(
                    chunk_list(unique_keywords, batch_size),
                    start=1,
                ):
                    self.log(f"Fetching batch {batch_number}. Keywords: {len(batch)}")
                    all_metrics.update(get_historical_metrics(ads_client, batch))
            except Exception as error:
                if "ads_client" in locals():
                    self.log_keyword_planner_error(
                        error,
                        workflow="Fill Search Volume",
                        ads_client=ads_client,
                    )
                else:
                    self.log_error(error, area="ads")
                return

            try:
                total_updates = self.write_metrics(
                    spreadsheet,
                    ready_items,
                    all_metrics,
                )
                self.log(f"Done. Updated original cells: {total_updates}")
            except Exception as error:
                self.log_error(error, area="sheets")

        self.run_threaded("Starting volume fill...", task)

    def collect_ready_items(
        self,
        headers,
        rows,
        start_row,
        end_row,
        status_column,
        source_sheet_column,
        column_pairs,
    ):
        required_columns = {status_column, source_sheet_column}
        for keyword_column, volume_cell_column in column_pairs:
            required_columns.add(keyword_column)
            required_columns.add(volume_cell_column)

        missing_columns = sorted(required_columns.difference(headers))
        if missing_columns:
            raise ValueError(
                "Missing required columns in the selected tab: "
                + ", ".join(missing_columns)
            )

        ready_items = []
        for row_offset, row in enumerate(rows, start=2):
            if row_offset < start_row:
                continue
            if end_row is not None and row_offset > end_row:
                break

            status = str(row.get(status_column, "")).strip().upper()
            if status != "READY":
                continue

            source_sheet = str(row.get(source_sheet_column, "")).strip()
            if not source_sheet:
                continue

            for keyword_column, volume_cell_column in column_pairs:
                keyword = str(row.get(keyword_column, "")).strip()
                volume_cell = str(row.get(volume_cell_column, "")).strip()

                if not keyword or not volume_cell:
                    continue

                ready_items.append({
                    "source_sheet": source_sheet,
                    "keyword": keyword,
                    "volume_cell": volume_cell,
                })

        return ready_items

    def write_metrics(self, spreadsheet, ready_items, all_metrics):
        updates_by_sheet = defaultdict(list)

        for item in ready_items:
            keyword_key = normalize_keyword(item["keyword"])
            volume = all_metrics.get(keyword_key)
            if volume is None or volume == "":
                volume = 0

            updates_by_sheet[item["source_sheet"]].append({
                "range": item["volume_cell"],
                "values": [[volume]],
            })

        total_updates = 0
        for source_sheet_name, updates in updates_by_sheet.items():
            source_worksheet = resolve_worksheet(spreadsheet, source_sheet_name)
            source_worksheet.batch_update(
                updates,
                value_input_option="USER_ENTERED",
            )
            total_updates += len(updates)

        return total_updates

    def show_troubleshooting(self):
        messagebox.showinfo(
            "Troubleshooting",
            "\n".join([
                "invalid_grant: regenerate refresh token",
                "WorksheetNotFound: load sheets and choose correct tab",
                "403 Sheets: share sheet with service account as Editor",
                "SpreadsheetNotFound: check Spreadsheet ID",
                "quota/rate limit: reduce batch size",
                "permission denied Ads: check Google Ads account access and customer_id",
            ]),
        )


def main():
    root = Tk()
    app = KeywordPlannerGui(root)
    root.mainloop()


if __name__ == "__main__":
    main()
