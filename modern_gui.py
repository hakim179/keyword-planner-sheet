import json
import os
import re
import threading
import uuid
import webbrowser
import sys
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk
import gspread
from google.oauth2.service_account import Credentials

from app_paths import (
    get_google_ads_config_source,
    get_google_ads_yaml_path,
    get_service_account_path,
    get_settings_path,
)
from config import CUSTOMER_ID, GEO_TARGETS, LANGUAGES, SPREADSHEET_ID
from google_ads_oauth import MissingOAuthClientCredentials, NoNewRefreshToken, reauthorize_google_ads
from google_ads_config import load_google_ads_config
from google_ads_diagnostics import format_runtime_google_ads_diagnostic
from google_ads_runtime import configure_safe_logging, load_client, log_runtime_diagnostic
from setup_state import SETUP_INCOMPLETE_MESSAGE, is_setup_complete
from setup_wizard import open_setup_wizard
from service_account_info import get_service_account_email
from gui import (
    chunk_list,
    diagnostic_message,
    normalize_keyword,
    parse_spreadsheet_id,
    sanitize_text,
    validate_batch_size,
    validate_rows,
)


def get_ads_client():
    path = get_google_ads_yaml_path()
    if not path.exists():
        raise FileNotFoundError("Google Ads configuration is missing. Open Setup Wizard.")
    load_google_ads_config(path)
    return load_client(path)


def get_ads_customer_id():
    """Use the app setting, retaining the old value for dev compatibility."""
    try:
        values = json.loads(get_settings_path().read_text(encoding="utf-8"))
        return str(values.get("customer_id") or CUSTOMER_ID).replace("-", "").replace(" ", "")
    except Exception:
        return str(CUSTOMER_ID).replace("-", "")


def is_ads_oauth_error(error):
    text = f"{type(error).__name__} {error}".lower()
    return any(marker in text for marker in (
        "invalid_grant",
        "refresherror",
        "refresh token",
        "credentials.refresh",
        "token has been expired",
        "token has been revoked",
    ))


SETTINGS_FILE = get_settings_path()
DEFAULT_SETTINGS = {
    "spreadsheet_id": SPREADSHEET_ID,
    "country": "Egypt",
    "language": "Arabic",
    "batch_size": "100",
    "theme": "Dark",
    "recent_spreadsheets": [],
    "customer_id": "",
    "setup_complete": False,
}

SHEETS_SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
)


def get_sheet_client():
    credentials = Credentials.from_service_account_file(
        str(get_service_account_path()), scopes=SHEETS_SCOPES
    )
    return gspread.authorize(credentials)

RESULT_HEADERS = [
    "run_id",
    "family_id",
    "family_name",
    "source_seed",
    "keyword",
    "avg_monthly_searches",
    "competition",
    "competition_index",
    "low_top_page_bid",
    "high_top_page_bid",
    "country",
    "language",
    "pulled_at",
]


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load_settings():
    if not SETTINGS_FILE.exists():
        return DEFAULT_SETTINGS.copy()

    try:
        with SETTINGS_FILE.open("r", encoding="utf-8") as file:
            saved = json.load(file)
    except Exception:
        return DEFAULT_SETTINGS.copy()

    settings = DEFAULT_SETTINGS.copy()
    for key, value in saved.items():
        if key == "recent_spreadsheets" and isinstance(value, list):
            settings[key] = value
        elif key == "setup_complete":
            settings[key] = bool(value)
        else:
            settings[key] = str(value)
    return settings


def save_settings(settings):
    recent_spreadsheets = []
    for item in settings.get("recent_spreadsheets", []):
        if not isinstance(item, dict):
            continue
        recent_spreadsheets.append(
            {
                "name": str(item.get("name", "")).strip(),
                "spreadsheet_id": str(item.get("spreadsheet_id", "")).strip(),
                "url": str(item.get("url", "")).strip(),
            }
        )

    safe_settings = {
        "spreadsheet_id": settings.get("spreadsheet_id", ""),
        "country": settings.get("country", "Egypt"),
        "language": settings.get("language", "Arabic"),
        "batch_size": settings.get("batch_size", "100"),
        "theme": settings.get("theme", "Dark"),
        "recent_spreadsheets": recent_spreadsheets,
        "customer_id": str(settings.get("customer_id", "")).strip(),
        "setup_complete": bool(settings.get("setup_complete", False)),
    }
    with SETTINGS_FILE.open("w", encoding="utf-8") as file:
        json.dump(safe_settings, file, indent=2)


def normalize_spreadsheet_reference(value):
    cleaned = str(value).strip()
    if not cleaned:
        raise ValueError("Spreadsheet ID/URL is empty. Enter a Spreadsheet ID or URL.")

    if cleaned.startswith("http://") or cleaned.startswith("https://"):
        match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", cleaned)
        if not match:
            raise ValueError("Spreadsheet URL is invalid. Paste the full Google Sheets URL or the ID only.")
        spreadsheet_id = match.group(1)
    else:
        spreadsheet_id = cleaned.split("?")[0].strip("/")
        if "/" in spreadsheet_id:
            raise ValueError("Spreadsheet ID/URL is invalid. Paste the full Google Sheets URL or the ID only.")

    return {
        "spreadsheet_id": spreadsheet_id,
        "url": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


def merge_recent_spreadsheet(items, entry):
    normalized_entry = {
        "name": str(entry.get("name", "")).strip(),
        "spreadsheet_id": str(entry.get("spreadsheet_id", "")).strip(),
        "url": str(entry.get("url", "")).strip(),
    }
    if not normalized_entry["spreadsheet_id"]:
        return list(items)

    updated = []
    inserted = False
    for item in items:
        if not isinstance(item, dict):
            continue
        if str(item.get("spreadsheet_id", "")).strip() == normalized_entry["spreadsheet_id"]:
            updated.append(normalized_entry)
            inserted = True
        else:
            updated.append(item)

    if not inserted:
        updated.insert(0, normalized_entry)

    return updated[:12]


def short_spreadsheet(value):
    cleaned = str(value).strip()
    if not cleaned:
        return "No spreadsheet"
    try:
        cleaned = parse_spreadsheet_id(cleaned)
    except Exception:
        pass
    if len(cleaned) <= 14:
        return cleaned
    return f"{cleaned[:6]}...{cleaned[-6:]}"


def column_letter_is_valid(value):
    return bool(re.fullmatch(r"[A-Za-z]+", str(value).strip()))


def parse_column_pairs(value):
    cleaned = str(value).strip()
    if not cleaned:
        raise ValueError("Column Pairs is empty. Use a format like A:B, C:D, E:F.")

    pairs = []
    for raw_pair in cleaned.split(","):
        pair = raw_pair.strip()
        if not pair:
            continue
        if ":" not in pair:
            raise ValueError("Column Pairs is invalid. Use a format like A:B, C:D, E:F.")

        left, right = pair.split(":", 1)
        keyword_col = left.strip().upper()
        volume_col = right.strip().upper()
        if not column_letter_is_valid(keyword_col) or not column_letter_is_valid(volume_col):
            raise ValueError("Column Pairs is invalid. Use column letters only, like A:B.")
        if keyword_col == volume_col:
            raise ValueError("Column Pairs is invalid. Keyword and volume columns must be different.")

        pairs.append((keyword_col, volume_col))

    if not pairs:
        raise ValueError("Column Pairs is empty. Use a format like A:B, C:D, E:F.")
    return pairs


def column_to_index(column):
    total = 0
    for char in column.upper():
        total = total * 26 + (ord(char) - ord("A") + 1)
    return total - 1


def get_cell(values, index):
    if index >= len(values):
        return ""
    row = values[index]
    if not row:
        return ""
    return str(row[0]).strip()


def micros_to_currency(value):
    if value is None:
        return ""
    return round(value / 1_000_000, 2)


def get_historical_metrics(ads_client, keywords, country, language):
    service = ads_client.get_service("KeywordPlanIdeaService")

    request = ads_client.get_type("GenerateKeywordHistoricalMetricsRequest")
    request.customer_id = get_ads_customer_id()
    request.keywords.extend(keywords)
    request.geo_target_constants.append(GEO_TARGETS.get(country, GEO_TARGETS["Egypt"]))
    request.language = LANGUAGES.get(language, LANGUAGES["Arabic"])
    request.keyword_plan_network = ads_client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH

    response = service.generate_keyword_historical_metrics(request=request)

    results = {}
    for item in response.results:
        results[normalize_keyword(item.text)] = item.keyword_metrics.avg_monthly_searches
    return results


def get_keyword_ideas(ads_client, seed_keyword, country, language, max_results):
    service = ads_client.get_service("KeywordPlanIdeaService")

    request = ads_client.get_type("GenerateKeywordIdeasRequest")
    request.customer_id = get_ads_customer_id()
    request.language = LANGUAGES.get(language, LANGUAGES["Arabic"])
    request.geo_target_constants.append(GEO_TARGETS.get(country, GEO_TARGETS["Egypt"]))
    request.include_adult_keywords = False
    request.keyword_plan_network = ads_client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
    request.keyword_seed.keywords.append(seed_keyword)

    ideas = []
    for idea in service.generate_keyword_ideas(request=request):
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


def set_spreadsheet_reference_text(variable, text):
    cleaned = str(text or "").strip()
    variable.set("")
    variable.set(cleaned)
    return cleaned


class ModernKeywordPlannerApp(ctk.CTk):
    def __init__(self):
        self.settings = load_settings()
        ctk.set_appearance_mode(self.settings.get("theme", "Dark"))
        ctk.set_default_color_theme("blue")

        super().__init__()
        log_runtime_diagnostic()
        self.title("Keyword Planner Sheet")
        self.geometry("1180x760")
        self.minsize(1080, 680)

        if not is_setup_complete():
            self.withdraw()
            self.after(0, lambda: self.open_ads_setup_wizard(first_run=True))
            return

        self._build_dashboard()

    def _build_dashboard(self):

        self.sheet_status = "Not tested"
        self.ads_status = "Not tested"
        self.last_ads_test = "Not tested"
        self.last_ads_reconnect = "Never"
        self.last_run_status = "No runs yet"
        self.last_updated_cells = "0"
        self.last_selected_sheet = "-"
        self.current_spreadsheet_name = "-"
        self.current_spreadsheet_id = "-"
        self.current_spreadsheet_url = "-"
        self.is_running = False
        self.current_page = "Dashboard"
        self.sheet_names = []
        self.page_buttons = {}
        self.reconnect_buttons = []

        self.build_shell()
        self.build_pages()
        self.show_page("Dashboard")
        self.refresh_header()
        if get_google_ads_yaml_path().exists():
            if get_google_ads_config_source() == "AppData":
                self.log("Using Google Ads config from AppData.")
            else:
                self.log("Using Google Ads local development fallback.")

    def build_shell(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.sidebar = ctk.CTkFrame(self, width=220, corner_radius=0)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_rowconfigure(8, weight=1)

        ctk.CTkLabel(
            self.sidebar,
            text="Keyword\nPlanner",
            font=ctk.CTkFont(size=24, weight="bold"),
            justify="left",
        ).grid(row=0, column=0, padx=22, pady=(26, 20), sticky="w")

        pages = [
            "Dashboard",
            "Fill Search Volume",
            "Generate Keyword Ideas",
            "Settings",
            "Logs / Troubleshooting",
        ]
        for index, page in enumerate(pages, start=1):
            button = ctk.CTkButton(
                self.sidebar,
                text=page,
                anchor="w",
                height=42,
                fg_color="transparent",
                command=lambda name=page: self.show_page(name),
            )
            button.grid(row=index, column=0, padx=14, pady=5, sticky="ew")
            self.page_buttons[page] = button

        self.main = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.main.grid(row=0, column=1, sticky="nsew")
        self.main.grid_columnconfigure(0, weight=1)
        self.main.grid_rowconfigure(1, weight=1)

        self.header = ctk.CTkFrame(self.main, corner_radius=0)
        self.header.grid(row=0, column=0, sticky="ew")
        self.header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            self.header,
            text="Keyword Planner Sheet",
            font=ctk.CTkFont(size=24, weight="bold"),
        ).grid(row=0, column=0, padx=22, pady=(16, 4), sticky="w")

        self.header_spreadsheet = ctk.CTkLabel(self.header, text="", text_color="#9ca3af")
        self.header_spreadsheet.grid(row=1, column=0, padx=22, pady=(0, 14), sticky="w")

        badge_row = ctk.CTkFrame(self.header, fg_color="transparent")
        badge_row.grid(row=0, column=2, rowspan=2, padx=16, pady=14, sticky="e")
        self.sheet_badge = self.status_badge(badge_row, "Sheets: Not tested", "neutral")
        self.sheet_badge.pack(side="left", padx=5)
        self.ads_badge = self.status_badge(badge_row, "Ads: Not tested", "neutral")
        self.ads_badge.pack(side="left", padx=5)
        self.header_test_button = ctk.CTkButton(
            badge_row,
            text="Test Connections",
            height=34,
            command=self.test_connections,
        )
        self.header_test_button.pack(side="left", padx=(10, 0))

        self.content = ctk.CTkFrame(self.main, fg_color="transparent")
        self.content.grid(row=1, column=0, sticky="nsew", padx=18, pady=18)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

    def build_pages(self):
        self.pages = {}
        self.pages["Dashboard"] = self.dashboard_page()
        self.pages["Fill Search Volume"] = self.volume_page()
        self.pages["Generate Keyword Ideas"] = self.ideas_page()
        self.pages["Settings"] = self.settings_page()
        self.pages["Logs / Troubleshooting"] = self.logs_page()
        self.refresh_spreadsheet_dropdowns()

    def page_frame(self):
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        frame.grid_columnconfigure(0, weight=1)
        return frame

    def card(self, parent, title=None):
        frame = ctk.CTkFrame(parent, corner_radius=14)
        if title:
            ctk.CTkLabel(
                frame,
                text=title,
                font=ctk.CTkFont(size=16, weight="bold"),
            ).pack(anchor="w", padx=18, pady=(16, 8))
        return frame

    def status_badge(self, parent, text, status):
        return ctk.CTkLabel(
            parent,
            text=text,
            fg_color=self.badge_colors(status)[0],
            text_color=self.badge_colors(status)[1],
            corner_radius=999,
            width=138,
            height=30,
            font=ctk.CTkFont(size=12, weight="bold"),
        )

    def badge_colors(self, status):
        colors = {
            "success": ("#14532d", "#bbf7d0"),
            "error": ("#7f1d1d", "#fecaca"),
            "warning": ("#713f12", "#fde68a"),
            "neutral": ("#374151", "#d1d5db"),
        }
        return colors.get(status, colors["neutral"])

    def label_entry(self, parent, label, variable, placeholder="", width=180):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkLabel(frame, text=label).pack(anchor="w", pady=(0, 5))
        entry = ctk.CTkEntry(frame, textvariable=variable, placeholder_text=placeholder, width=width)
        entry.pack(fill="x")
        self.enable_entry_clipboard(entry, variable, label)
        return frame, entry

    def label_option(self, parent, label, variable, values, width=180):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkLabel(frame, text=label).pack(anchor="w", pady=(0, 5))
        option = ctk.CTkOptionMenu(frame, variable=variable, values=values, width=width)
        option.pack(fill="x")
        return frame, option

    def dashboard_page(self):
        frame = self.page_frame()
        frame.grid_columnconfigure((0, 1, 2), weight=1)

        ctk.CTkLabel(
            frame,
            text="Dashboard",
            font=ctk.CTkFont(size=26, weight="bold"),
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 14))

        self.dashboard_cards = {}
        card_specs = [
            ("Google Sheets status", "sheet"),
            ("Google Ads status", "ads"),
            ("Last run status", "last"),
            ("Last updated cells", "updated"),
            ("Last selected sheet", "selected"),
        ]
        for index, (title, key) in enumerate(card_specs):
            card = self.card(frame)
            card.grid(row=1 + index // 3, column=index % 3, sticky="nsew", padx=7, pady=7)
            ctk.CTkLabel(card, text=title, text_color="#9ca3af").pack(anchor="w", padx=18, pady=(16, 6))
            value = ctk.CTkLabel(card, text="-", font=ctk.CTkFont(size=21, weight="bold"))
            value.pack(anchor="w", padx=18, pady=(0, 18))
            self.dashboard_cards[key] = value

        quick = self.card(frame, "Quick actions")
        quick.grid(row=3, column=0, columnspan=3, sticky="ew", padx=7, pady=(18, 7))
        row = ctk.CTkFrame(quick, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=(0, 18))
        details = ctk.CTkFrame(quick, fg_color="transparent")
        details.pack(fill="x", padx=18, pady=(0, 8))
        self.dashboard_detail_labels = []
        for text in [
            f"Spreadsheet: {self.current_spreadsheet_name}",
            f"Short ID: {self.current_spreadsheet_id}",
            f"URL: {self.current_spreadsheet_url}",
            f"Last tab: {self.last_selected_sheet}",
        ]:
            label = ctk.CTkLabel(details, text=text, anchor="w")
            label.pack(fill="x")
            self.dashboard_detail_labels.append(label)
        service_email = get_service_account_email()
        service_row = ctk.CTkFrame(quick, fg_color="transparent")
        service_row.pack(fill="x", padx=18, pady=(0, 12))
        service_text = (
            f"Service Account Email: {service_email}"
            if service_email else
            "Service Account file is not imported yet. Open Setup Wizard and import service-account.json."
        )
        ctk.CTkLabel(service_row, text=service_text, anchor="w").pack(side="left", fill="x", expand=True)
        if service_email:
            ctk.CTkButton(
                service_row,
                text="Copy",
                width=72,
                command=lambda value=service_email: self.copy_service_account_email(value),
            ).pack(side="left", padx=(10, 0))
        ctk.CTkButton(row, text="Fill Search Volume", height=42, command=lambda: self.show_page("Fill Search Volume")).pack(side="left", padx=(0, 10))
        ctk.CTkButton(row, text="Generate Keyword Ideas", height=42, fg_color="#6d28d9", command=lambda: self.show_page("Generate Keyword Ideas")).pack(side="left", padx=10)
        ctk.CTkButton(row, text="Test Connections", height=42, fg_color="#374151", command=self.test_connections).pack(side="left", padx=10)
        reconnect = ctk.CTkButton(row, text="Reconnect Google Ads Account", height=42, fg_color="#7c3aed", command=self.reconnect_google_ads)
        reconnect.pack(side="left", padx=10)
        self.reconnect_buttons.append(reconnect)
        return frame

    def volume_page(self):
        frame = self.page_frame()
        self.volume_vars = {
            "spreadsheet": ctk.StringVar(value=self.settings["spreadsheet_id"]),
            "sheet": ctk.StringVar(value=""),
            "country": ctk.StringVar(value=self.settings["country"]),
            "language": ctk.StringVar(value=self.settings["language"]),
            "start": ctk.StringVar(value="2"),
            "end": ctk.StringVar(value=""),
            "pairs": ctk.StringVar(value="A:B, C:D, E:F"),
            "batch": ctk.StringVar(value=self.settings["batch_size"]),
            "max_rows": ctk.StringVar(value="200"),
            "no_data": ctk.StringVar(value="0"),
            "skip_existing": ctk.BooleanVar(value=True),
            "dry_run": ctk.BooleanVar(value=True),
        }

        ctk.CTkLabel(frame, text="Fill Search Volume", font=ctk.CTkFont(size=26, weight="bold")).grid(row=0, column=0, sticky="w", pady=(0, 12))

        sheet_card = self.card(frame, "Spreadsheet")
        sheet_card.grid(row=1, column=0, sticky="ew", pady=8)
        sheet_card.grid_columnconfigure(0, weight=1)
        top = ctk.CTkFrame(sheet_card, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(0, 18))
        self.volume_recent_var = ctk.StringVar(value="")
        self.volume_spreadsheet_option = ctk.CTkOptionMenu(
            top,
            variable=self.volume_recent_var,
            values=["Choose a saved spreadsheet"],
            width=260,
            command=lambda value: self.on_saved_spreadsheet_selected(value, "volume"),
        )
        self.volume_spreadsheet_option.pack(side="left", padx=(0, 10))
        self.volume_spreadsheet_entry = ctk.CTkEntry(top, textvariable=self.volume_vars["spreadsheet"], placeholder_text="Spreadsheet ID or URL")
        self.volume_spreadsheet_entry.configure(state="normal")
        self.volume_spreadsheet_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.volume_spreadsheet_entry.bind("<Control-v>", lambda event: self.handle_paste_for_field("volume", self.volume_vars["spreadsheet"], self.volume_spreadsheet_entry))
        self.volume_spreadsheet_entry.bind("<Control-V>", lambda event: self.handle_paste_for_field("volume", self.volume_vars["spreadsheet"], self.volume_spreadsheet_entry))
        self.volume_spreadsheet_entry.bind("<Shift-Insert>", lambda event: self.handle_paste_for_field("volume", self.volume_vars["spreadsheet"], self.volume_spreadsheet_entry))
        self.volume_spreadsheet_entry.bind("<Button-3>", lambda event: self.show_spreadsheet_context_menu(event, self.volume_vars["spreadsheet"], "volume"))
        ctk.CTkButton(top, text="Paste", width=80, command=lambda: self.handle_paste_for_field("volume", self.volume_vars["spreadsheet"], self.volume_spreadsheet_entry)).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Load Tabs", width=120, command=lambda: self.load_sheets_for("volume")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Save", width=90, command=lambda: self.save_current_spreadsheet("volume")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Remove", width=90, command=lambda: self.remove_selected_spreadsheet("volume")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Open", width=90, command=self.open_current_spreadsheet).pack(side="left")

        url_frame = ctk.CTkFrame(sheet_card, fg_color="transparent")
        url_frame.pack(fill="x", padx=18, pady=(0, 8))
        self.volume_url_label = ctk.CTkLabel(url_frame, text="Spreadsheet URL: ", anchor="w")
        self.volume_url_label.pack(fill="x")

        workflow = self.card(frame, "Direct range workflow")
        workflow.grid(row=2, column=0, sticky="ew", pady=8)
        grid = ctk.CTkFrame(workflow, fg_color="transparent")
        grid.pack(fill="x", padx=18, pady=(0, 18))
        for col in range(4):
            grid.grid_columnconfigure(col, weight=1)

        self.volume_sheet_option = self.add_option_grid(grid, "Source Sheet", self.volume_vars["sheet"], ["Load sheets first"], 0, 0)
        self.add_option_grid(grid, "Country", self.volume_vars["country"], list(GEO_TARGETS.keys()), 0, 1)
        self.add_option_grid(grid, "Language", self.volume_vars["language"], list(LANGUAGES.keys()), 0, 2)
        self.add_entry_grid(grid, "Column Pairs", self.volume_vars["pairs"], "A:B, C:D, E:F", 0, 3)
        self.add_entry_grid(grid, "Start Row", self.volume_vars["start"], "2", 1, 0)
        self.add_entry_grid(grid, "End Row", self.volume_vars["end"], "Optional", 1, 1)
        self.add_entry_grid(grid, "Batch Size", self.volume_vars["batch"], "100", 1, 2)
        self.add_entry_grid(grid, "Max Rows To Process", self.volume_vars["max_rows"], "200", 1, 3)
        self.add_entry_grid(grid, "No Data Value", self.volume_vars["no_data"], "0", 2, 0)

        toggle_row = ctk.CTkFrame(workflow, fg_color="transparent")
        toggle_row.pack(fill="x", padx=18, pady=(0, 18))
        ctk.CTkSwitch(toggle_row, text="Skip Existing Volumes", variable=self.volume_vars["skip_existing"]).pack(side="left", padx=(0, 22))
        ctk.CTkSwitch(toggle_row, text="Dry Run", variable=self.volume_vars["dry_run"], command=self.refresh_volume_run_text).pack(side="left")

        actions = ctk.CTkFrame(workflow, fg_color="transparent")
        actions.pack(fill="x", padx=18, pady=(0, 18))
        ctk.CTkButton(actions, text="Preview", height=40, fg_color="#374151", command=self.preview_volume).pack(side="left", padx=(0, 10))
        self.volume_run_button = ctk.CTkButton(actions, text="Run Preview Only", height=40, command=self.run_volume)
        self.volume_run_button.pack(side="left")
        self.refresh_volume_run_text()
        return frame

    def ideas_page(self):
        frame = self.page_frame()
        self.ideas_vars = {
            "spreadsheet": ctk.StringVar(value=self.settings["spreadsheet_id"]),
            "input_sheet": ctk.StringVar(value=""),
            "results_sheet": ctk.StringVar(value=""),
            "country": ctk.StringVar(value=self.settings["country"]),
            "language": ctk.StringVar(value=self.settings["language"]),
            "start": ctk.StringVar(value="2"),
            "end": ctk.StringVar(value=""),
            "seed_col": ctk.StringVar(value="C"),
            "family_id_col": ctk.StringVar(value="A"),
            "family_name_col": ctk.StringVar(value="B"),
            "max_results": ctk.StringVar(value="100"),
            "dry_run": ctk.BooleanVar(value=True),
        }

        ctk.CTkLabel(frame, text="Generate Keyword Ideas", font=ctk.CTkFont(size=26, weight="bold")).grid(row=0, column=0, sticky="w", pady=(0, 12))

        sheet_card = self.card(frame, "Spreadsheet")
        sheet_card.grid(row=1, column=0, sticky="ew", pady=8)
        top = ctk.CTkFrame(sheet_card, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(0, 18))
        self.ideas_recent_var = ctk.StringVar(value="")
        self.ideas_spreadsheet_option = ctk.CTkOptionMenu(
            top,
            variable=self.ideas_recent_var,
            values=["Choose a saved spreadsheet"],
            width=260,
            command=lambda value: self.on_saved_spreadsheet_selected(value, "ideas"),
        )
        self.ideas_spreadsheet_option.pack(side="left", padx=(0, 10))
        self.ideas_spreadsheet_entry = ctk.CTkEntry(top, textvariable=self.ideas_vars["spreadsheet"], placeholder_text="Spreadsheet ID or URL")
        self.ideas_spreadsheet_entry.configure(state="normal")
        self.ideas_spreadsheet_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.ideas_spreadsheet_entry.bind("<Control-v>", lambda event: self.handle_paste_for_field("ideas", self.ideas_vars["spreadsheet"], self.ideas_spreadsheet_entry))
        self.ideas_spreadsheet_entry.bind("<Control-V>", lambda event: self.handle_paste_for_field("ideas", self.ideas_vars["spreadsheet"], self.ideas_spreadsheet_entry))
        self.ideas_spreadsheet_entry.bind("<Shift-Insert>", lambda event: self.handle_paste_for_field("ideas", self.ideas_vars["spreadsheet"], self.ideas_spreadsheet_entry))
        self.ideas_spreadsheet_entry.bind("<Button-3>", lambda event: self.show_spreadsheet_context_menu(event, self.ideas_vars["spreadsheet"], "ideas"))
        ctk.CTkButton(top, text="Paste", width=80, command=lambda: self.handle_paste_for_field("ideas", self.ideas_vars["spreadsheet"], self.ideas_spreadsheet_entry)).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Load Tabs", width=120, command=lambda: self.load_sheets_for("ideas")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Save", width=90, command=lambda: self.save_current_spreadsheet("ideas")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Remove", width=90, command=lambda: self.remove_selected_spreadsheet("ideas")).pack(side="left", padx=(0, 6))
        ctk.CTkButton(top, text="Open", width=90, command=self.open_current_spreadsheet).pack(side="left")

        url_frame = ctk.CTkFrame(sheet_card, fg_color="transparent")
        url_frame.pack(fill="x", padx=18, pady=(0, 8))
        self.ideas_url_label = ctk.CTkLabel(url_frame, text="Spreadsheet URL: ", anchor="w")
        self.ideas_url_label.pack(fill="x")

        workflow = self.card(frame, "Range workflow")
        workflow.grid(row=2, column=0, sticky="ew", pady=8)
        grid = ctk.CTkFrame(workflow, fg_color="transparent")
        grid.pack(fill="x", padx=18, pady=(0, 18))
        for col in range(4):
            grid.grid_columnconfigure(col, weight=1)

        self.ideas_input_option = self.add_option_grid(grid, "Input Sheet", self.ideas_vars["input_sheet"], ["Load sheets first"], 0, 0)
        self.ideas_results_option = self.add_option_grid(grid, "Results Sheet (tab)", self.ideas_vars["results_sheet"], ["Load sheets first"], 0, 1)
        self.add_option_grid(grid, "Country", self.ideas_vars["country"], list(GEO_TARGETS.keys()), 0, 2)
        self.add_option_grid(grid, "Language", self.ideas_vars["language"], list(LANGUAGES.keys()), 0, 3)
        self.add_entry_grid(grid, "Start Row", self.ideas_vars["start"], "2", 1, 0)
        self.add_entry_grid(grid, "End Row", self.ideas_vars["end"], "Optional", 1, 1)
        self.add_entry_grid(grid, "Seed Keyword Column", self.ideas_vars["seed_col"], "C", 1, 2)
        self.add_entry_grid(grid, "Family ID Column", self.ideas_vars["family_id_col"], "A", 1, 3)
        self.add_entry_grid(grid, "Family Name Column", self.ideas_vars["family_name_col"], "B", 2, 0)
        self.add_entry_grid(grid, "Max Results Per Seed", self.ideas_vars["max_results"], "100", 2, 1)

        toggle_row = ctk.CTkFrame(workflow, fg_color="transparent")
        toggle_row.pack(fill="x", padx=18, pady=(0, 18))
        ctk.CTkSwitch(toggle_row, text="Dry Run", variable=self.ideas_vars["dry_run"], command=self.refresh_ideas_run_text).pack(side="left")

        actions = ctk.CTkFrame(workflow, fg_color="transparent")
        actions.pack(fill="x", padx=18, pady=(0, 18))
        ctk.CTkButton(actions, text="Preview", height=40, fg_color="#374151", command=self.preview_ideas).pack(side="left", padx=(0, 10))
        self.ideas_run_button = ctk.CTkButton(actions, text="Run Preview Only", height=40, command=self.run_ideas)
        self.ideas_run_button.pack(side="left")
        self.refresh_ideas_run_text()
        return frame

    def settings_page(self):
        frame = self.page_frame()
        self.settings_vars = {
            "spreadsheet": ctk.StringVar(value=self.settings["spreadsheet_id"]),
            "country": ctk.StringVar(value=self.settings["country"]),
            "language": ctk.StringVar(value=self.settings["language"]),
            "batch": ctk.StringVar(value=self.settings["batch_size"]),
            "theme": ctk.StringVar(value=self.settings["theme"]),
        }

        ctk.CTkLabel(frame, text="Settings", font=ctk.CTkFont(size=26, weight="bold")).grid(row=0, column=0, sticky="w", pady=(0, 12))
        settings_card = self.card(frame, "Defaults")
        settings_card.grid(row=1, column=0, sticky="ew", pady=8)
        grid = ctk.CTkFrame(settings_card, fg_color="transparent")
        grid.pack(fill="x", padx=18, pady=(0, 18))
        for col in range(2):
            grid.grid_columnconfigure(col, weight=1)

        self.add_entry_grid(grid, "Default Spreadsheet ID", self.settings_vars["spreadsheet"], "Spreadsheet ID or URL", 0, 0, paste_button=True)
        self.add_option_grid(grid, "Default Country", self.settings_vars["country"], list(GEO_TARGETS.keys()), 0, 1)
        self.add_option_grid(grid, "Default Language", self.settings_vars["language"], list(LANGUAGES.keys()), 1, 0)
        self.add_entry_grid(grid, "Default Batch Size", self.settings_vars["batch"], "100", 1, 1)
        self.add_option_grid(grid, "Theme", self.settings_vars["theme"], ["Dark", "Light", "System"], 2, 0)
        ctk.CTkButton(settings_card, text="Save Settings", height=40, command=self.save_current_settings).pack(anchor="w", padx=18, pady=(0, 18))
        settings_actions = ctk.CTkFrame(settings_card, fg_color="transparent")
        settings_actions.pack(fill="x", padx=18, pady=(0, 18))
        reconnect = ctk.CTkButton(settings_actions, text="Reconnect Google Ads Account", command=self.reconnect_google_ads)
        reconnect.pack(side="left", padx=(0, 10))
        self.reconnect_buttons.append(reconnect)
        ctk.CTkButton(settings_actions, text="Open Setup Wizard", fg_color="#374151", command=self.open_ads_setup_wizard).pack(side="left")
        sheets_account = self.card(frame, "Google Sheets Service Account")
        sheets_account.grid(row=2, column=0, sticky="ew", pady=8)
        service_email = get_service_account_email()
        service_text = (
            f"Service Account Email: {service_email}"
            if service_email else
            "Service Account file is not imported yet. Open Setup Wizard and import service-account.json."
        )
        ctk.CTkLabel(sheets_account, text=service_text, justify="left", anchor="w").pack(
            fill="x", padx=18, pady=(0, 10 if service_email else 18)
        )
        if service_email:
            ctk.CTkButton(
                sheets_account,
                text="Copy Service Account Email",
                command=lambda value=service_email: self.copy_service_account_email(value),
            ).pack(anchor="w", padx=18, pady=(0, 18))
        diagnostic = self.card(frame, "Google Ads diagnostics")
        diagnostic.grid(row=3, column=0, sticky="ew", pady=8)
        self.ads_diagnostic_label = ctk.CTkLabel(diagnostic, text="", justify="left", anchor="w")
        self.ads_diagnostic_label.pack(fill="x", padx=18, pady=(0, 18))
        self.refresh_ads_diagnostics()
        return frame

    def refresh_ads_diagnostics(self):
        if not hasattr(self, "ads_diagnostic_label"):
            return
        path = get_google_ads_yaml_path()
        self.ads_diagnostic_label.configure(text="\n".join((
            f"Active Google Ads config: {get_google_ads_config_source()}",
            f"Google Ads config file exists: {'Yes' if path.exists() else 'No'}",
            f"Last Google Ads test: {self.last_ads_test}",
            f"Last reconnect time: {self.last_ads_reconnect}",
        )))

    def logs_page(self):
        frame = self.page_frame()
        ctk.CTkLabel(frame, text="Logs / Troubleshooting", font=ctk.CTkFont(size=26, weight="bold")).grid(row=0, column=0, sticky="w", pady=(0, 12))
        actions = ctk.CTkFrame(frame, fg_color="transparent")
        actions.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        ctk.CTkButton(actions, text="Clear logs", fg_color="#7f1d1d", command=self.clear_logs).pack(side="left", padx=(0, 10))
        ctk.CTkButton(actions, text="Copy logs", fg_color="#374151", command=self.copy_logs).pack(side="left", padx=(0, 10))
        ctk.CTkButton(actions, text="Troubleshooting guide", command=self.show_troubleshooting).pack(side="left")
        reconnect = ctk.CTkButton(actions, text="Reconnect Google Ads Account", fg_color="#7c3aed", command=self.reconnect_google_ads)
        reconnect.pack(side="left", padx=10)
        self.reconnect_buttons.append(reconnect)

        self.log_box = ctk.CTkTextbox(frame, height=520, wrap="word")
        self.log_box.grid(row=2, column=0, sticky="nsew")
        frame.grid_rowconfigure(2, weight=1)
        self.log("Ready. Dry Run is ON by default for safety.")
        return frame

    def add_entry_grid(self, parent, label, variable, placeholder, row, column, paste_button=False):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkLabel(frame, text=label).pack(anchor="w", pady=(0, 5))
        entry_row = ctk.CTkFrame(frame, fg_color="transparent")
        entry_row.pack(fill="x")
        entry = ctk.CTkEntry(entry_row, textvariable=variable, placeholder_text=placeholder)
        entry.pack(side="left", fill="x", expand=True)
        self.enable_entry_clipboard(entry, variable, label)
        if paste_button:
            ctk.CTkButton(
                entry_row,
                text="Paste",
                width=72,
                command=lambda: self.paste_text_field(variable, label, entry),
            ).pack(side="left", padx=(6, 0))
        frame.grid(row=row, column=column, sticky="ew", padx=7, pady=8)
        return frame

    def add_option_grid(self, parent, label, variable, values, row, column):
        frame = ctk.CTkFrame(parent, fg_color="transparent")
        ctk.CTkLabel(frame, text=label).pack(anchor="w", pady=(0, 5))
        option = ctk.CTkOptionMenu(frame, variable=variable, values=values)
        option.pack(fill="x")
        frame.grid(row=row, column=column, sticky="ew", padx=7, pady=8)
        return option

    def show_page(self, name):
        self.current_page = name
        for page_name, frame in self.pages.items():
            frame.grid_forget()
            color = "#2563eb" if page_name == name else "transparent"
            self.page_buttons[page_name].configure(fg_color=color)
        self.pages[name].grid(row=0, column=0, sticky="nsew")
        self.refresh_header()

    def handle_paste_for_field(self, target, variable, entry=None):
        try:
            clipboard_value = self.clipboard_get()
        except tk.TclError as error:
            self._report_clipboard_error(error)
            return "break"

        clipboard_value = str(clipboard_value).strip()
        if not clipboard_value:
            self.log("Clipboard is empty.")
            return "break"

        set_spreadsheet_reference_text(variable, clipboard_value)
        self.log("Pasted into Spreadsheet ID or URL.")
        if entry is not None:
            entry.focus_set()
            entry.icursor("end")
        return "break"

    def enable_entry_clipboard(self, entry, variable, label):
        paste = lambda event: self.paste_text_field(variable, label, entry)
        entry.bind("<Control-v>", paste)
        entry.bind("<Control-V>", paste)
        entry.bind("<Shift-Insert>", paste)
        entry.bind(
            "<Button-3>",
            lambda event: self.show_entry_context_menu(event, variable, label, entry),
        )

    def paste_text_field(self, variable, label, entry=None):
        try:
            value = self.clipboard_get()
        except tk.TclError as error:
            self._report_clipboard_error(error)
            return "break"

        value = str(value).strip()
        if not value:
            self.log("Clipboard is empty.")
            return "break"

        variable.set(value)
        if entry is not None:
            entry.focus_set()
            entry.icursor("end")
        self.log(f"Pasted into {label}.")
        return "break"

    def _report_clipboard_error(self, error):
        message = str(error).lower()
        if "selection doesn't exist" in message or "selection does not exist" in message:
            self.log("Clipboard is empty.")
        else:
            self.log("Could not read clipboard. Try Ctrl+V.")

    def show_entry_context_menu(self, event, variable, label, entry):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Paste", command=lambda: self.paste_text_field(variable, label, entry))
        menu.add_command(label="Clear", command=lambda: variable.set(""))
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def clear_spreadsheet_reference(self, variable):
        variable.set("")

    def show_spreadsheet_context_menu(self, event, variable, target):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Paste", command=lambda: self.handle_paste_for_field(target, variable, event.widget))
        menu.add_command(label="Clear", command=lambda: self.clear_spreadsheet_reference(variable))
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def refresh_header(self):
        current_id = self.active_spreadsheet_text()
        sheet_color = "success" if self.sheet_status == "Connected" else "error" if self.sheet_status == "Error" else "neutral"
        ads_color = "success" if self.ads_status == "Connected" else "error" if self.ads_status == "Error" else "neutral"
        self.header_spreadsheet.configure(text=f"Spreadsheet: {short_spreadsheet(current_id)}")
        self.sheet_badge.configure(
            text=f"Sheets: {self.sheet_status}",
            fg_color=self.badge_colors(sheet_color)[0],
            text_color=self.badge_colors(sheet_color)[1],
        )
        self.ads_badge.configure(
            text=f"Ads: {self.ads_status}",
            fg_color=self.badge_colors(ads_color)[0],
            text_color=self.badge_colors(ads_color)[1],
        )
        self.dashboard_cards["sheet"].configure(text=self.sheet_status)
        self.dashboard_cards["ads"].configure(text=self.ads_status)
        self.dashboard_cards["last"].configure(text=self.last_run_status)
        self.dashboard_cards["updated"].configure(text=self.last_updated_cells)
        self.dashboard_cards["selected"].configure(text=self.last_selected_sheet)
        if hasattr(self, "dashboard_detail_labels"):
            self.dashboard_detail_labels[0].configure(text=f"Spreadsheet: {self.current_spreadsheet_name}")
            self.dashboard_detail_labels[1].configure(text=f"Short ID: {self.current_spreadsheet_id}")
            self.dashboard_detail_labels[2].configure(text=f"URL: {self.current_spreadsheet_url}")
            self.dashboard_detail_labels[3].configure(text=f"Last tab: {self.last_selected_sheet}")

    def active_spreadsheet_text(self):
        if self.current_page == "Generate Keyword Ideas" and hasattr(self, "ideas_vars"):
            value = self.ideas_vars["spreadsheet"].get().strip()
            if value:
                return value
        if hasattr(self, "volume_vars"):
            value = self.volume_vars["spreadsheet"].get().strip()
            if value:
                return value
        return self.settings.get("spreadsheet_id", "")

    def log(self, message):
        safe_message = sanitize_text(message)

        def write():
            self.log_box.insert("end", safe_message + "\n")
            self.log_box.see("end")

        self.after(0, write)

    def log_error(self, error, area=None):
        if isinstance(error, FileNotFoundError):
            self.log(SETUP_INCOMPLETE_MESSAGE)
            return
        self.log(diagnostic_message(error, area=area))

    def log_keyword_planner_error(self, error, workflow, ads_client=None):
        self.log(format_runtime_google_ads_diagnostic(
            error=error,
            workflow=workflow,
            customer_id=get_ads_customer_id(),
            login_customer_id=getattr(ads_client, "login_customer_id", None),
            config_source=get_google_ads_config_source(),
        ))

    def set_progress(self, value):
        self.after(0, lambda: self.progress_bar.set(max(0, min(1, value))))

    def set_running(self, running):
        self.is_running = running
        state = "disabled" if running else "normal"
        buttons = [
            self.header_test_button,
            self.volume_run_button,
            self.ideas_run_button,
        ]
        buttons.extend(self.reconnect_buttons)
        for button in buttons:
            button.configure(state=state)

    def run_threaded(self, title, target):
        if self.is_running:
            self.log("Another task is already running. Please wait until it finishes.")
            return

        def worker():
            self.after(0, lambda: self.set_running(True))
            self.log(title)
            try:
                target()
            except Exception as error:
                self.log_error(error)
                self.last_run_status = "Failed"
            finally:
                self.after(0, lambda: self.set_running(False))
                self.after(0, self.refresh_header)

        threading.Thread(target=worker, daemon=True).start()

    @property
    def progress_bar(self):
        if not hasattr(self, "_progress_bar"):
            self._progress_bar = ctk.CTkProgressBar(self.header, width=240)
            self._progress_bar.grid(row=1, column=1, sticky="e", padx=12, pady=(0, 14))
            self._progress_bar.set(0)
        return self._progress_bar

    def update_spreadsheet_display(self, target, reference, name=None):
        display_text = reference.get("url", "")
        if target == "volume":
            self.volume_vars["spreadsheet"].set(reference.get("spreadsheet_id", ""))
            self.volume_url_label.configure(text=f"Spreadsheet URL: {display_text}")
        else:
            self.ideas_vars["spreadsheet"].set(reference.get("spreadsheet_id", ""))
            self.ideas_url_label.configure(text=f"Spreadsheet URL: {display_text}")

        self.current_spreadsheet_name = name or reference.get("spreadsheet_id", "")
        self.current_spreadsheet_id = reference.get("spreadsheet_id", "")
        self.current_spreadsheet_url = display_text
        self.settings["spreadsheet_id"] = reference.get("spreadsheet_id", "")
        self.refresh_header()

    def on_saved_spreadsheet_selected(self, selected_name, target):
        if not selected_name or selected_name == "Choose a saved spreadsheet":
            return
        for item in self.settings.get("recent_spreadsheets", []):
            if str(item.get("name", "")).strip() == selected_name:
                self.apply_saved_spreadsheet(item, target)
                return

    def apply_saved_spreadsheet(self, entry, target):
        ref = normalize_spreadsheet_reference(entry.get("spreadsheet_id", ""))
        ref["url"] = entry.get("url", ref["url"])
        self.update_spreadsheet_display(target, ref, name=entry.get("name", ""))
        self.log(f"Selected spreadsheet: {entry.get('name', entry.get('spreadsheet_id', ''))}")
        self.log(f"Spreadsheet URL: {ref['url']}")

    def save_current_spreadsheet(self, target):
        try:
            reference = normalize_spreadsheet_reference(
                self.volume_vars["spreadsheet"].get()
                if target == "volume"
                else self.ideas_vars["spreadsheet"].get()
            )
            client = get_sheet_client()
            spreadsheet = client.open_by_key(reference["spreadsheet_id"])
            entry = {
                "name": spreadsheet.title,
                "spreadsheet_id": reference["spreadsheet_id"],
                "url": reference["url"],
            }
            self.settings["recent_spreadsheets"] = merge_recent_spreadsheet(
                self.settings.get("recent_spreadsheets", []),
                entry,
            )
            self.settings["spreadsheet_id"] = reference["spreadsheet_id"]
            save_settings(self.settings)
            self.refresh_spreadsheet_dropdowns()
            self.update_spreadsheet_display(target, reference, name=entry["name"])
            self.log(f"Saved spreadsheet: {entry['name']}")
        except Exception as error:
            self.log_error(error, area="sheets")

    def remove_selected_spreadsheet(self, target):
        selected_name = self.volume_recent_var.get() if target == "volume" else self.ideas_recent_var.get()
        if not selected_name or selected_name == "Choose a saved spreadsheet":
            self.log("No saved spreadsheet selected to remove.")
            return
        remaining = []
        for item in self.settings.get("recent_spreadsheets", []):
            if str(item.get("name", "")).strip() != selected_name:
                remaining.append(item)
        self.settings["recent_spreadsheets"] = remaining
        save_settings(self.settings)
        self.refresh_spreadsheet_dropdowns()
        self.log(f"Removed spreadsheet: {selected_name}")

    def open_current_spreadsheet(self):
        url = self.current_spreadsheet_url
        if not url:
            try:
                reference = normalize_spreadsheet_reference(
                    self.volume_vars["spreadsheet"].get()
                    if self.current_page == "Fill Search Volume"
                    else self.ideas_vars["spreadsheet"].get()
                )
                url = reference["url"]
            except Exception as error:
                self.log_error(error)
                return
        webbrowser.open(url)
        self.log(f"Opened spreadsheet: {url}")

    def refresh_spreadsheet_dropdowns(self):
        entries = self.settings.get("recent_spreadsheets", [])
        choices = ["Choose a saved spreadsheet"] + [
            str(item.get("name", "")).strip() or str(item.get("spreadsheet_id", "")).strip()
            for item in entries
            if isinstance(item, dict) and str(item.get("spreadsheet_id", "")).strip()
        ]
        if hasattr(self, "volume_spreadsheet_option"):
            self.volume_spreadsheet_option.configure(values=choices)
            if self.volume_recent_var.get() not in choices:
                self.volume_recent_var.set(choices[0])
        if hasattr(self, "ideas_spreadsheet_option"):
            self.ideas_spreadsheet_option.configure(values=choices)
            if self.ideas_recent_var.get() not in choices:
                self.ideas_recent_var.set(choices[0])

    def load_sheets_for(self, target):
        try:
            reference = normalize_spreadsheet_reference(
                self.volume_vars["spreadsheet"].get()
                if target == "volume"
                else self.ideas_vars["spreadsheet"].get()
            )
            spreadsheet_id = reference["spreadsheet_id"]
        except Exception as error:
            self.log_error(error)
            return

        def task():
            try:
                self.set_progress(0.2)
                self.log("Loading tabs...")
                client = get_sheet_client()
                spreadsheet = client.open_by_key(spreadsheet_id)
                names = [worksheet.title for worksheet in spreadsheet.worksheets()]
                self.sheet_names = names
                self.sheet_status = "Connected"
                self.last_run_status = "Loaded sheets"
                self.after(0, lambda: self.apply_sheet_names(target, names))
                self.update_spreadsheet_display(target, reference, name=spreadsheet.title)
                self.log(f"Selected spreadsheet: {spreadsheet.title}")
                self.log(f"Spreadsheet URL: {reference['url']}")
                self.log(f"Tabs loaded: {len(names)}")
                self.settings["recent_spreadsheets"] = merge_recent_spreadsheet(
                    self.settings.get("recent_spreadsheets", []),
                    {
                        "name": spreadsheet.title,
                        "spreadsheet_id": spreadsheet_id,
                        "url": reference["url"],
                    },
                )
                self.settings["spreadsheet_id"] = spreadsheet_id
                save_settings(self.settings)
                self.refresh_spreadsheet_dropdowns()
                self.set_progress(1)
            except Exception as error:
                self.sheet_status = "Error"
                self.log_error(error, area="sheets")
                self.set_progress(0)

        self.run_threaded("Loading sheet tabs...", task)

    def apply_sheet_names(self, target, names):
        safe_names = names or ["No sheets found"]
        if target == "volume":
            self.volume_sheet_option.configure(values=safe_names)
            if names:
                self.volume_vars["sheet"].set(names[0])
        else:
            self.ideas_input_option.configure(values=safe_names)
            self.ideas_results_option.configure(values=safe_names)
            if names:
                self.ideas_vars["input_sheet"].set(names[0])
                self.ideas_vars["results_sheet"].set(names[0])
        self.refresh_header()

    def apply_sheet_names_everywhere(self, names):
        self.apply_sheet_names("volume", names)
        self.apply_sheet_names("ideas", names)

    def test_connections(self):
        try:
            spreadsheet_id = parse_spreadsheet_id(self.active_spreadsheet_text())
        except Exception as error:
            self.log_error(error)
            return

        def task():
            self.set_progress(0.1)
            try:
                client = get_sheet_client()
                spreadsheet = client.open_by_key(spreadsheet_id)
                names = [worksheet.title for worksheet in spreadsheet.worksheets()]
                self.sheet_status = "Connected"
                self.sheet_names = names
                self.after(0, lambda: self.apply_sheet_names_everywhere(names))
                self.log(f"Sheets connection successful. Tabs found: {len(names)}")
            except Exception as error:
                self.sheet_status = "Error"
                self.log_error(error, area="sheets")

            self.set_progress(0.55)
            try:
                self.log("Using Google Ads config from AppData." if get_google_ads_config_source() == "AppData" else "Using Google Ads local development fallback.")
                self.log("Google Ads config reloaded.")
                ads_client = get_ads_client()
                customer_service = ads_client.get_service("CustomerService")
                customers = list(customer_service.list_accessible_customers().resource_names)
                self.ads_status = "Connected"
                self.last_ads_test = "Connected"
                self.log(f"Google Ads connection successful. Accessible customers: {len(customers)}")
                for customer in customers:
                    self.log(f"- {customer}")
            except Exception as error:
                self.ads_status = "Error"
                self.last_ads_test = "Error"
                if is_ads_oauth_error(error):
                    self.log("Google Ads authorization is invalid or expired. Use Reconnect Google Ads Account.")
                    self.after(0, self.show_ads_reauthorization_dialog)
                else:
                    self.log_error(error, area="ads")
            self.after(0, self.refresh_ads_diagnostics)

            self.last_run_status = "Connections tested"
            self.set_progress(1)

        self.run_threaded("Testing Google Sheets and Google Ads connections...", task)

    def show_ads_reauthorization_dialog(self):
        if getattr(self, "_reauth_dialog", None) and self._reauth_dialog.winfo_exists():
            return
        dialog = ctk.CTkToplevel(self)
        self._reauth_dialog = dialog
        dialog.title("Google Ads account needs re-authorization")
        dialog.geometry("590x270")
        dialog.transient(self)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text="Google Ads account needs re-authorization", font=ctk.CTkFont(size=20, weight="bold")).pack(anchor="w", padx=24, pady=(24, 12))
        ctk.CTkLabel(
            dialog,
            text="Your Google Ads refresh token is invalid or expired. You can reconnect now. The app will safely update the AppData google-ads.yaml file.",
            wraplength=535,
            justify="left",
        ).pack(anchor="w", padx=24, pady=(0, 22))
        row = ctk.CTkFrame(dialog, fg_color="transparent")
        row.pack(fill="x", padx=24)
        ctk.CTkButton(row, text="Reconnect Google Ads Account", command=lambda: (dialog.destroy(), self.reconnect_google_ads())).pack(side="left", padx=(0, 10))
        ctk.CTkButton(row, text="Cancel", fg_color="#374151", command=dialog.destroy).pack(side="left")

    def open_ads_setup_wizard(self, first_run=False):
        def completed():
            self.settings = load_settings()
            if not is_setup_complete():
                messagebox.showerror("Setup incomplete", SETUP_INCOMPLETE_MESSAGE, parent=self)
                return
            if not hasattr(self, "main"):
                self._build_dashboard()
            self.deiconify()
            self.lift()
            self.refresh_header()

        return open_setup_wizard(
            self,
            authorize_callback=self.reconnect_google_ads,
            finish_callback=completed,
            first_run=first_run,
            spreadsheet_id_callback=self.active_spreadsheet_text,
        )

    def show_missing_oauth_credentials(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("OAuth client credentials are missing")
        dialog.geometry("570x230")
        dialog.transient(self)
        dialog.grab_set()
        ctk.CTkLabel(dialog, text="OAuth client credentials are missing", font=ctk.CTkFont(size=20, weight="bold")).pack(anchor="w", padx=24, pady=(24, 12))
        ctk.CTkLabel(dialog, text="OAuth client credentials are missing. Open Setup Wizard and enter Client ID and Client Secret first.", wraplength=520, justify="left").pack(anchor="w", padx=24, pady=(0, 20))
        ctk.CTkButton(dialog, text="Open Setup Wizard", command=lambda: (dialog.destroy(), self.open_ads_setup_wizard())).pack(anchor="w", padx=24)

    def reconnect_google_ads(self):
        def task():
            try:
                success = reauthorize_google_ads(self, self.log)
            except MissingOAuthClientCredentials:
                self.ads_status = "Error"
                self.after(0, self.show_missing_oauth_credentials)
                return
            except NoNewRefreshToken as error:
                message = str(error)
                self.after(0, lambda: messagebox.showwarning(
                    "No new refresh token",
                    message,
                    parent=self,
                ))
                return
            if not success:
                self.ads_status = "Error"
                self.after(0, lambda: messagebox.showerror(
                    "Google Ads re-authorization failed",
                    "Google Ads re-authorization failed. Please try again or open Setup Wizard to check your Client ID and Client Secret.",
                    parent=self,
                ))
                return

            self.log("Testing Google Ads connection...")
            self.last_ads_reconnect = now_text()
            try:
                self.log("Google Ads config reloaded.")
                ads_client = get_ads_client()
                service = ads_client.get_service("CustomerService")
                customers = list(service.list_accessible_customers().resource_names)
                self.ads_status = "Connected"
                self.last_ads_test = "Connected"
                self.log(f"Google Ads connection successful. Accessible customers: {len(customers)}")
                self.after(0, lambda: messagebox.showinfo(
                    "Google Ads connected",
                    "Google Ads account reconnected successfully.",
                    parent=self,
                ))
            except Exception as error:
                self.ads_status = "Error"
                self.last_ads_test = "Error"
                if is_ads_oauth_error(error):
                    self.log("Google Ads authorization is still invalid or expired. Try reconnecting again.")
                else:
                    self.log_error(error, area="ads")
                self.after(0, lambda: messagebox.showerror(
                    "Google Ads connection failed",
                    "The authorization was saved, but Google Ads connection testing failed. Open Logs / Troubleshooting for details.",
                    parent=self,
                ))
            self.after(0, self.refresh_ads_diagnostics)

        self.run_threaded("Opening browser for Google Ads authorization...", task)

    def validate_common_sheet(self, vars_dict, sheet_key):
        spreadsheet_id = parse_spreadsheet_id(vars_dict["spreadsheet"].get())
        sheet_name = vars_dict[sheet_key].get().strip()
        if not sheet_name or sheet_name in {"Load sheets first", "No sheets found"}:
            raise ValueError("No sheet selected. Click Load Sheets and choose a sheet.")
        return spreadsheet_id, sheet_name

    def validate_volume_inputs(self):
        spreadsheet_id, sheet_name = self.validate_common_sheet(self.volume_vars, "sheet")
        start_row, end_row = validate_rows(self.volume_vars["start"].get(), self.volume_vars["end"].get())
        pairs = parse_column_pairs(self.volume_vars["pairs"].get())
        batch_size = validate_batch_size(self.volume_vars["batch"].get())

        try:
            max_rows = int(self.volume_vars["max_rows"].get().strip())
        except ValueError as exc:
            raise ValueError("Max Rows To Process must be a number.") from exc
        if max_rows < 1:
            raise ValueError("Max Rows To Process must be at least 1.")

        effective_end = end_row or start_row + max_rows - 1
        effective_end = min(effective_end, start_row + max_rows - 1)

        return {
            "spreadsheet_id": spreadsheet_id,
            "sheet_name": sheet_name,
            "country": self.volume_vars["country"].get(),
            "language": self.volume_vars["language"].get(),
            "start_row": start_row,
            "end_row": effective_end,
            "pairs": pairs,
            "batch_size": batch_size,
            "skip_existing": self.volume_vars["skip_existing"].get(),
            "no_data": self.volume_vars["no_data"].get(),
            "dry_run": self.volume_vars["dry_run"].get(),
        }

    def collect_volume_targets(self, worksheet, inputs):
        scanned_rows = inputs["end_row"] - inputs["start_row"] + 1
        blank_keywords = 0
        skipped_existing = 0
        targets = []

        for keyword_col, volume_col in inputs["pairs"]:
            keyword_values = worksheet.get(
                f"{keyword_col}{inputs['start_row']}:{keyword_col}{inputs['end_row']}"
            )
            volume_values = worksheet.get(
                f"{volume_col}{inputs['start_row']}:{volume_col}{inputs['end_row']}"
            )

            for index in range(scanned_rows):
                row_number = inputs["start_row"] + index
                keyword = get_cell(keyword_values, index)
                current_volume = get_cell(volume_values, index)

                if not keyword:
                    blank_keywords += 1
                    continue
                if inputs["skip_existing"] and current_volume:
                    skipped_existing += 1
                    continue

                targets.append({
                    "keyword": keyword,
                    "cell": f"{volume_col}{row_number}",
                    "row": row_number,
                })

        return {
            "scanned_rows": scanned_rows,
            "blank_keywords": blank_keywords,
            "skipped_existing": skipped_existing,
            "targets": targets,
        }

    def preview_volume(self):
        try:
            inputs = self.validate_volume_inputs()
        except Exception as error:
            self.log_error(error)
            return

        def task():
            try:
                self.set_progress(0.2)
                spreadsheet = get_sheet_client().open_by_key(inputs["spreadsheet_id"])
                worksheet = spreadsheet.worksheet(inputs["sheet_name"])
                report = self.collect_volume_targets(worksheet, inputs)
                self.last_selected_sheet = inputs["sheet_name"]
                self.last_run_status = "Previewed volume fill"
                self.log_volume_preview(report)
                self.set_progress(1)
            except Exception as error:
                self.log_error(error, area="sheets")
                self.set_progress(0)

        self.run_threaded("Previewing direct range volume fill...", task)

    def log_volume_preview(self, report):
        self.log(f"Scanned rows: {report['scanned_rows']}")
        self.log(f"Blank keyword cells: {report['blank_keywords']}")
        self.log(f"Skipped existing volume cells: {report['skipped_existing']}")
        self.log(f"Selected keyword count: {len(report['targets'])}")
        self.log("First 10 target updates preview:")
        for item in report["targets"][:10]:
            self.log(f"- {item['keyword']} -> {item['cell']}")

    def run_volume(self):
        try:
            inputs = self.validate_volume_inputs()
        except Exception as error:
            self.log_error(error)
            return

        if not inputs["dry_run"]:
            confirmed = messagebox.askyesno(
                "Write to Google Sheet?",
                "Dry Run is OFF. This will write search volumes to the selected volume columns. Continue?",
            )
            if not confirmed:
                self.log("Run cancelled before writing.")
                return

        def task():
            keyword_planner_request = False
            try:
                self.set_progress(0.05)
                spreadsheet = get_sheet_client().open_by_key(inputs["spreadsheet_id"])
                worksheet = spreadsheet.worksheet(inputs["sheet_name"])
                report = self.collect_volume_targets(worksheet, inputs)
                targets = report["targets"]
                self.log_volume_preview(report)
                if not targets:
                    self.last_run_status = "No volume targets"
                    return

                unique_keywords = []
                seen = set()
                for item in targets:
                    key = normalize_keyword(item["keyword"])
                    if key not in seen:
                        seen.add(key)
                        unique_keywords.append(item["keyword"])

                if inputs["dry_run"]:
                    self.last_run_status = "Dry run completed"
                    self.last_updated_cells = "0"
                    self.log("Dry Run is ON. No cells were written.")
                    self.set_progress(1)
                    return

                ads_client = get_ads_client()
                metrics = {}
                batches = list(chunk_list(unique_keywords, inputs["batch_size"]))
                for index, batch in enumerate(batches, start=1):
                    self.log(f"Fetching batch {index} of {len(batches)}. Keywords: {len(batch)}")
                    keyword_planner_request = True
                    metrics.update(get_historical_metrics(ads_client, batch, inputs["country"], inputs["language"]))
                    keyword_planner_request = False
                    self.set_progress(0.15 + 0.65 * (index / max(1, len(batches))))

                updates = []
                for item in targets:
                    volume = metrics.get(normalize_keyword(item["keyword"]), inputs["no_data"])
                    updates.append({"range": item["cell"], "values": [[volume]]})

                worksheet.batch_update(updates, value_input_option="USER_ENTERED")
                self.last_run_status = "Volume fill completed"
                self.last_updated_cells = str(len(updates))
                self.last_selected_sheet = inputs["sheet_name"]
                self.log(f"Done. Updated cells: {len(updates)}")
                self.set_progress(1)
            except Exception as error:
                area = "ads" if "ads_client" in locals() else "sheets"
                self.last_run_status = "Failed"
                if area == "ads" and keyword_planner_request:
                    self.log_keyword_planner_error(error, "Fill Search Volume", ads_client)
                else:
                    self.log_error(error, area=area)
                self.set_progress(0)

        self.run_threaded("Running direct range volume fill...", task)

    def validate_ideas_inputs(self):
        spreadsheet_id, input_sheet = self.validate_common_sheet(self.ideas_vars, "input_sheet")
        results_sheet = self.ideas_vars["results_sheet"].get().strip()
        if not results_sheet or results_sheet in {"Load sheets first", "No sheets found"}:
            raise ValueError("No results sheet selected. Click Load Sheets and choose a results sheet.")

        start_row, end_row = validate_rows(self.ideas_vars["start"].get(), self.ideas_vars["end"].get())
        for label, key in [
            ("Seed Keyword Column", "seed_col"),
            ("Family ID Column", "family_id_col"),
            ("Family Name Column", "family_name_col"),
        ]:
            if not column_letter_is_valid(self.ideas_vars[key].get()):
                raise ValueError(f"{label} must be a column letter, like A or C.")

        try:
            max_results = int(self.ideas_vars["max_results"].get().strip())
        except ValueError as exc:
            raise ValueError("Max Results Per Seed must be a number.") from exc
        if max_results < 1:
            raise ValueError("Max Results Per Seed must be at least 1.")

        return {
            "spreadsheet_id": spreadsheet_id,
            "input_sheet": input_sheet,
            "results_sheet": results_sheet,
            "country": self.ideas_vars["country"].get(),
            "language": self.ideas_vars["language"].get(),
            "start_row": start_row,
            "end_row": end_row,
            "seed_col": self.ideas_vars["seed_col"].get().strip().upper(),
            "family_id_col": self.ideas_vars["family_id_col"].get().strip().upper(),
            "family_name_col": self.ideas_vars["family_name_col"].get().strip().upper(),
            "max_results": max_results,
            "dry_run": self.ideas_vars["dry_run"].get(),
        }

    def collect_seed_rows(self, worksheet, inputs):
        values = worksheet.get_all_values()
        seed_index = column_to_index(inputs["seed_col"])
        family_id_index = column_to_index(inputs["family_id_col"])
        family_name_index = column_to_index(inputs["family_name_col"])
        end_row = inputs["end_row"] or len(values)

        seeds = []
        scanned = 0
        blank_seeds = 0
        for row_number in range(inputs["start_row"], end_row + 1):
            scanned += 1
            row = values[row_number - 1] if row_number - 1 < len(values) else []
            seed = str(row[seed_index]).strip() if seed_index < len(row) else ""
            if not seed:
                blank_seeds += 1
                continue
            seeds.append({
                "seed": seed,
                "family_id": str(row[family_id_index]).strip() if family_id_index < len(row) else "",
                "family_name": str(row[family_name_index]).strip() if family_name_index < len(row) else "",
            })

        return {"scanned": scanned, "blank_seeds": blank_seeds, "seeds": seeds}

    def preview_ideas(self):
        try:
            inputs = self.validate_ideas_inputs()
        except Exception as error:
            self.log_error(error)
            return

        def task():
            try:
                self.set_progress(0.2)
                spreadsheet = get_sheet_client().open_by_key(inputs["spreadsheet_id"])
                worksheet = spreadsheet.worksheet(inputs["input_sheet"])
                report = self.collect_seed_rows(worksheet, inputs)
                self.last_selected_sheet = inputs["input_sheet"]
                self.last_run_status = "Previewed keyword ideas"
                self.log(f"Scanned rows: {report['scanned']}")
                self.log(f"Blank seed cells: {report['blank_seeds']}")
                self.log(f"Selected seed count: {len(report['seeds'])}")
                self.log("First 10 seeds preview:")
                for item in report["seeds"][:10]:
                    self.log(f"- {item['seed']}")
                self.set_progress(1)
            except Exception as error:
                self.log_error(error, area="sheets")
                self.set_progress(0)

        self.run_threaded("Previewing keyword ideas input range...", task)

    def run_ideas(self):
        try:
            inputs = self.validate_ideas_inputs()
        except Exception as error:
            self.log_error(error)
            return

        if not inputs["dry_run"]:
            confirmed = messagebox.askyesno(
                "Write keyword ideas?",
                "Dry Run is OFF. This will append keyword ideas to the results sheet. Continue?",
            )
            if not confirmed:
                self.log("Run cancelled before writing.")
                return

        def task():
            keyword_planner_request = False
            try:
                self.set_progress(0.05)
                spreadsheet = get_sheet_client().open_by_key(inputs["spreadsheet_id"])
                input_sheet = spreadsheet.worksheet(inputs["input_sheet"])
                results_sheet = spreadsheet.worksheet(inputs["results_sheet"])
                report = self.collect_seed_rows(input_sheet, inputs)
                seeds = report["seeds"]
                self.log(f"Selected seed count: {len(seeds)}")
                if not seeds:
                    self.last_run_status = "No seeds found"
                    return
                if inputs["dry_run"]:
                    self.last_run_status = "Dry run completed"
                    self.log("Dry Run is ON. No keyword ideas were written.")
                    self.set_progress(1)
                    return

                ads_client = get_ads_client()
                run_id = str(uuid.uuid4())[:8]
                output_rows = []
                for index, item in enumerate(seeds, start=1):
                    self.log(f"Fetching ideas for seed {index} of {len(seeds)}: {item['seed']}")
                    keyword_planner_request = True
                    ideas = get_keyword_ideas(
                        ads_client,
                        item["seed"],
                        inputs["country"],
                        inputs["language"],
                        inputs["max_results"],
                    )
                    keyword_planner_request = False
                    for idea in ideas:
                        output_rows.append([
                            run_id,
                            item["family_id"],
                            item["family_name"],
                            item["seed"],
                            idea["keyword"],
                            idea["avg_monthly_searches"],
                            idea["competition"],
                            idea["competition_index"],
                            idea["low_top_page_bid"],
                            idea["high_top_page_bid"],
                            inputs["country"],
                            inputs["language"],
                            now_text(),
                        ])
                    self.set_progress(0.1 + 0.75 * (index / max(1, len(seeds))))

                if output_rows:
                    existing = results_sheet.row_values(1)
                    if not existing:
                        results_sheet.append_row(RESULT_HEADERS, value_input_option="USER_ENTERED")
                    results_sheet.append_rows(output_rows, value_input_option="USER_ENTERED")

                self.last_run_status = "Keyword ideas completed"
                self.last_updated_cells = str(len(output_rows))
                self.last_selected_sheet = inputs["input_sheet"]
                self.log(f"Done. Keyword idea rows written: {len(output_rows)}")
                self.set_progress(1)
            except Exception as error:
                area = "ads" if "ads_client" in locals() else "sheets"
                self.last_run_status = "Failed"
                if area == "ads" and keyword_planner_request:
                    self.log_keyword_planner_error(error, "Generate Keyword Ideas", ads_client)
                else:
                    self.log_error(error, area=area)
                self.set_progress(0)

        self.run_threaded("Running keyword ideas generation...", task)

    def refresh_volume_run_text(self):
        if self.volume_vars["dry_run"].get():
            self.volume_run_button.configure(text="Run Preview Only")
        else:
            self.volume_run_button.configure(text="Run - Write to Sheet")

    def refresh_ideas_run_text(self):
        if self.ideas_vars["dry_run"].get():
            self.ideas_run_button.configure(text="Run Preview Only")
        else:
            self.ideas_run_button.configure(text="Run - Write to Sheet")

    def save_current_settings(self):
        try:
            validate_batch_size(self.settings_vars["batch"].get())
            settings = {
                "spreadsheet_id": self.settings_vars["spreadsheet"].get().strip(),
                "country": self.settings_vars["country"].get(),
                "language": self.settings_vars["language"].get(),
                "batch_size": self.settings_vars["batch"].get().strip(),
                "theme": self.settings_vars["theme"].get(),
                "setup_complete": bool(self.settings.get("setup_complete", False)),
                "recent_spreadsheets": self.settings.get("recent_spreadsheets", []),
                "customer_id": self.settings.get("customer_id", ""),
            }
            if settings["spreadsheet_id"]:
                parse_spreadsheet_id(settings["spreadsheet_id"])
            save_settings(settings)
            self.settings = settings
            ctk.set_appearance_mode(settings["theme"])
            self.volume_vars["spreadsheet"].set(settings["spreadsheet_id"])
            self.volume_vars["country"].set(settings["country"])
            self.volume_vars["language"].set(settings["language"])
            self.volume_vars["batch"].set(settings["batch_size"])
            self.ideas_vars["spreadsheet"].set(settings["spreadsheet_id"])
            self.ideas_vars["country"].set(settings["country"])
            self.ideas_vars["language"].set(settings["language"])
            self.log("Settings saved.")
            self.refresh_header()
        except Exception as error:
            self.log_error(error)

    def clear_logs(self):
        self.log_box.delete("1.0", "end")

    def copy_service_account_email(self, email):
        self.clipboard_clear()
        self.clipboard_append(str(email))
        self.log("Service Account Email copied to clipboard.")

    def copy_logs(self):
        text = self.log_box.get("1.0", "end").strip()
        self.clipboard_clear()
        self.clipboard_append(sanitize_text(text))
        self.log("Logs copied to clipboard.")

    def show_troubleshooting(self):
        messagebox.showinfo(
            "Troubleshooting",
            "\n".join([
                "invalid_grant: click Reconnect Google Ads Account",
                "invalid_client: check OAuth client_id/client_secret match",
                "USER_PERMISSION_DENIED / PERMISSION_DENIED: check Google Ads account access and customer_id",
                "developer token errors: check Google Ads API Center approval",
                "quota/rate limit: reduce batch size or wait before running again",
                "WorksheetNotFound: load sheets and choose the correct tab",
                "SpreadsheetNotFound: check Spreadsheet ID",
                "Google Sheets 403: share the sheet with the service account as Editor",
                "missing google-ads.yaml: open Setup Wizard and enter Google Ads credentials",
                "missing service-account.json: open Setup Wizard and import it",
            ]),
        )


def main():
    configure_safe_logging()
    self_test_output = os.environ.get("KEYWORD_PLANNER_PACKAGED_STEP4_TEST")
    if "--packaged-step4-test" in sys.argv:
        index = sys.argv.index("--packaged-step4-test")
        self_test_output = sys.argv[index + 1] if len(sys.argv) > index + 1 else ""
    if self_test_output and getattr(sys, "frozen", False):
        from packaged_step4_self_test import run
        run(self_test_output)
        return
    app = ModernKeywordPlannerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
