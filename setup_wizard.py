"""Five-step, first-run setup wizard for the modern GUI."""

import json
import logging
import shutil
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import yaml

from app_paths import (
    get_app_data_google_ads_yaml_path,
    get_app_data_service_account_path,
    get_settings_path,
)
from google_ads_diagnostics import classify_google_ads_error
from google_ads_runtime import list_accessible_customers, safe_exception_details
from google_ads_config import load_google_ads_config, normalize_login_customer_id, save_google_ads_config
from google_ads_oauth import is_valid_refresh_token, reauthorize_google_ads
from setup_state import setup_prerequisites_complete


FIELDS = (
    ("developer_token", "Developer Token", True),
    ("client_id", "Client ID", False),
    ("client_secret", "Client Secret", True),
    ("customer_id", "Customer ID", False),
    ("login_customer_id", "Login Customer ID (optional)", False),
)
LOGGER = logging.getLogger(__name__)


class FirstRunSetupWizard(ctk.CTkToplevel):
    def __init__(self, parent, authorize_callback=None, finish_callback=None,
                 first_run=False, spreadsheet_id_callback=None):
        super().__init__(parent)
        self.authorize_callback = authorize_callback
        self.finish_callback = finish_callback
        self.first_run = first_run
        self.spreadsheet_id_callback = spreadsheet_id_callback
        self.step = 0
        self.selected_service_file = None
        self.service_email = ""
        self.sheets_status = "Not tested"
        self.ads_status = "Not tested"
        self.keyword_planner_status = "Not tested"
        self.ads_test_stage = "Not tested"
        self.authorization_successful = self._has_authorization()
        self.ads_vars = {}
        self.ads_entries = {}
        self.secret_visibility_buttons = {}
        self.last_ads_diagnostic = None
        self.accessible_customer_ids = []
        self.spreadsheet_var = tk.StringVar(value=self._load_spreadsheet_id())

        self.title("First Run Setup Wizard")
        self.geometry("820x720")
        self.minsize(760, 650)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.grab_set()

        self.heading = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=25, weight="bold"))
        self.heading.pack(anchor="w", padx=30, pady=(24, 6))
        self.progress = ctk.CTkLabel(self, text="", text_color="#9ca3af")
        self.progress.pack(anchor="w", padx=30, pady=(0, 10))
        self.body = ctk.CTkScrollableFrame(self)
        self.body.pack(fill="both", expand=True, padx=24, pady=(0, 12))
        self.nav = ctk.CTkFrame(self, fg_color="transparent")
        self.nav.pack(fill="x", padx=30, pady=(0, 24))
        self.back_button = ctk.CTkButton(self.nav, text="Back", width=110, fg_color="#374151", command=self.back)
        self.back_button.pack(side="left")
        self.next_button = ctk.CTkButton(self.nav, text="Next", width=140, command=self.next)
        self.next_button.pack(side="right")
        self.show_step()

    def _close(self):
        if self.first_run:
            if messagebox.askyesno("Setup incomplete", "Setup is not complete. Close the application?", parent=self):
                self.master.destroy()
        else:
            self.destroy()

    def _clear(self):
        for widget in self.body.winfo_children():
            widget.destroy()

    def _text(self, value, color=None):
        label = ctk.CTkLabel(self.body, text=value, wraplength=710, justify="left", anchor="w", text_color=color)
        label.pack(fill="x", padx=12, pady=6)
        return label

    def show_step(self):
        self._clear()
        titles = ("Welcome", "Google Sheets Setup", "Google Ads API Setup", "Test Connections", "Finish")
        self.heading.configure(text=titles[self.step])
        self.progress.configure(text=f"Step {self.step + 1} of 5")
        self.back_button.configure(state="disabled" if self.step == 0 else "normal")
        self.next_button.configure(text="Start Setup" if self.step == 0 else ("Finish" if self.step == 4 else "Next"))
        (self._welcome, self._sheets, self._ads, self._tests, self._finish)[self.step]()

    def _welcome(self):
        self._text("This tool connects Google Ads Keyword Planner with Google Sheets.")
        self._text("You need your own Google APIs. No shared API keys are included.")
        self._text("Setup is done once and saved locally on this computer.")

    def _sheets(self):
        self._text("1. Create or open a Google Cloud project.\n2. Enable Google Sheets API.\n3. Create a Service Account.\n4. Download its JSON key.\n5. Import it here.")
        ctk.CTkButton(self.body, text="Import service-account.json", command=self.import_service_account).pack(anchor="w", padx=12, pady=12)
        current = get_app_data_service_account_path()
        name = self.selected_service_file.name if self.selected_service_file else (current.name if current.exists() else "No file selected")
        self.file_label = self._text(f"Selected file: {name}", "#9ca3af")
        self.email_label = self._text(f"Service Account Email: {self.service_email or self._saved_email() or 'Not available'}")
        ctk.CTkButton(self.body, text="Copy Service Account Email", fg_color="#374151", command=self.copy_email).pack(anchor="w", padx=12, pady=8)
        self._text("Share your Google Sheet with this email as Editor.")
        ctk.CTkLabel(self.body, text="Spreadsheet ID or URL").pack(anchor="w", padx=12, pady=(12, 1))
        ctk.CTkEntry(self.body, textvariable=self.spreadsheet_var).pack(fill="x", padx=12, pady=(0, 8))

    def _load_spreadsheet_id(self):
        try:
            values = json.loads(get_settings_path().read_text(encoding="utf-8"))
            return str(values.get("spreadsheet_id") or "").strip()
        except (OSError, ValueError, AttributeError):
            return ""

    def _save_spreadsheet_id(self):
        value = self.spreadsheet_var.get().strip()
        if not value:
            raise ValueError("Spreadsheet ID is required.")
        path = get_settings_path()
        try:
            values = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, ValueError):
            values = {}
        values["spreadsheet_id"] = value
        path.write_text(json.dumps(values, indent=2), encoding="utf-8")
        return value

    def import_service_account(self):
        filename = filedialog.askopenfilename(parent=self, title="Select service-account.json", filetypes=(("JSON files", "*.json"),))
        if not filename:
            return
        try:
            source = Path(filename)
            data = json.loads(source.read_text(encoding="utf-8"))
            email = str(data.get("client_email") or "").strip()
            if data.get("type") != "service_account" or not email or not data.get("private_key"):
                raise ValueError("This is not a valid service account JSON key.")
            destination = get_app_data_service_account_path()
            shutil.copyfile(source, destination)
            self.selected_service_file = source
            self.service_email = email
            self.file_label.configure(text=f"Selected file: {source.name}")
            self.email_label.configure(text=f"Service Account Email: {email}")
            messagebox.showinfo("File imported", "The service account file is valid and was saved securely in AppData.", parent=self)
        except Exception as error:
            messagebox.showerror("Invalid JSON", str(error), parent=self)

    def _saved_email(self):
        try:
            data = json.loads(get_app_data_service_account_path().read_text(encoding="utf-8"))
            return str(data.get("client_email") or "")
        except Exception:
            return ""

    def copy_email(self):
        email = self.service_email or self._saved_email()
        if not email:
            messagebox.showwarning("No email", "Import a valid service account JSON file first.", parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(email)

    def _load_ads(self):
        try:
            return load_google_ads_config(get_app_data_google_ads_yaml_path())
        except Exception:
            return {}

    def _load_customer_id(self):
        try:
            settings = json.loads(get_settings_path().read_text(encoding="utf-8"))
            return self._digits_only(settings.get("customer_id"))
        except Exception:
            return ""

    def _ads(self):
        self._text("Developer Token comes from Google Ads API Center.\nClient ID and Client Secret come from a Google Cloud OAuth Client.\nCustomer ID is the Google Ads account ID without dashes.\nLogin Customer ID is optional and is usually used for Manager Accounts.")
        ctk.CTkButton(
            self.body,
            text="Import existing google-ads.yaml",
            fg_color="#374151",
            command=self.import_google_ads_config,
        ).pack(anchor="w", padx=12, pady=(8, 4))
        current = self._load_ads()
        for key, label, secret in FIELDS:
            ctk.CTkLabel(self.body, text=label).pack(anchor="w", padx=12, pady=(7, 1))
            value = self._load_customer_id() if key == "customer_id" else current.get(key)
            var = tk.StringVar(value=str(value or ""))
            field_row = ctk.CTkFrame(self.body, fg_color="transparent")
            field_row.pack(fill="x", padx=12)
            entry = ctk.CTkEntry(field_row, textvariable=var, show="*" if secret else "")
            entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
            self._enable_entry_clipboard(entry, var, label)
            paste_button = ctk.CTkButton(
                field_row,
                text="Paste",
                width=72,
                command=lambda v=var, name=label, widget=entry: self._paste_into_field(v, name, widget),
            )
            paste_button.pack(side="left")
            if secret:
                visibility_button = ctk.CTkButton(field_row, text="Show", width=64)
                visibility_button.configure(
                    command=lambda widget=entry, button=visibility_button: self._toggle_secret_visibility(widget, button)
                )
                visibility_button.pack(side="left", padx=(8, 0))
                self.secret_visibility_buttons[key] = visibility_button
            self.ads_vars[key] = var
            self.ads_entries[key] = entry
        self.paste_status = self._text("", "#9ca3af")
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=16)
        ctk.CTkButton(row, text="Save Google Ads Config", command=self.save_ads).pack(side="left", padx=(0, 10))
        ctk.CTkButton(row, text="Authorize / Reconnect Google Ads Account", command=self.authorize).pack(side="left")
        self.auth_label = self._text("Authorization: Connected" if self.authorization_successful else "Authorization: Required")

    @staticmethod
    def _config_text(value):
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            return str(value).strip()
        return ""

    @staticmethod
    def _digits_only(value):
        return "".join(character for character in str(value or "") if character.isdigit())

    def import_google_ads_config(self):
        filename = filedialog.askopenfilename(
            parent=self,
            title="Select an existing google-ads.yaml",
            filetypes=(("YAML files", "*.yaml *.yml"),),
        )
        if not filename:
            return

        try:
            imported = yaml.safe_load(Path(filename).read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            messagebox.showerror(
                "Invalid YAML",
                "Invalid YAML file. Please select a valid google-ads.yaml file.",
                parent=self,
            )
            return
        except (OSError, UnicodeError):
            messagebox.showerror(
                "Could not read file",
                "Could not read the selected file.",
                parent=self,
            )
            return

        if not isinstance(imported, dict):
            messagebox.showerror(
                "Invalid YAML",
                "Invalid YAML file. Please select a valid google-ads.yaml file.",
                parent=self,
            )
            return

        required = ("developer_token", "client_id", "client_secret")
        missing = [key for key in required if not self._config_text(imported.get(key))]
        if missing:
            messagebox.showerror(
                "Missing fields",
                f"Google Ads config file is missing: {', '.join(missing)}",
                parent=self,
            )
            return

        existing = self._load_ads()
        current_customer_id = self.ads_vars["customer_id"].get()
        current_login_customer_id = self.ads_vars["login_customer_id"].get()
        imported_customer_id = self._config_text(imported.get("customer_id"))
        imported_login_customer_id = self._config_text(imported.get("login_customer_id"))

        customer_id = self._digits_only(imported_customer_id or current_customer_id)
        try:
            login_customer_id = normalize_login_customer_id(
                imported_login_customer_id or current_login_customer_id
            ) or ""
        except ValueError as error:
            messagebox.showerror("Invalid Login Customer ID", str(error), parent=self)
            return
        ids_cleaned = any(
            original and self._digits_only(original) != original
            for original in (imported_customer_id, imported_login_customer_id)
        )

        normalized = {
            "developer_token": self._config_text(imported.get("developer_token")),
            "client_id": self._config_text(imported.get("client_id")),
            "client_secret": self._config_text(imported.get("client_secret")),
            "refresh_token": (
                self._config_text(imported.get("refresh_token"))
                if "refresh_token" in imported
                else self._config_text(existing.get("refresh_token"))
            ),
            "use_proto_plus": True,
        }
        if login_customer_id:
            normalized["login_customer_id"] = login_customer_id

        try:
            destination = get_app_data_google_ads_yaml_path()
            normalized = save_google_ads_config(destination, normalized)
            self._save_customer_id(customer_id)
        except OSError:
            messagebox.showerror(
                "Could not save config",
                "Could not save the imported Google Ads config in AppData.",
                parent=self,
            )
            return

        for key in ("developer_token", "client_id", "client_secret"):
            self.ads_vars[key].set(normalized[key])
        for key in ("developer_token", "client_secret"):
            self.ads_entries[key].configure(show="*")
            self.secret_visibility_buttons[key].configure(text="Show")
        if "customer_id" in imported:
            self.ads_vars["customer_id"].set(customer_id)
        if "login_customer_id" in imported:
            self.ads_vars["login_customer_id"].set(login_customer_id)

        self.authorization_successful = is_valid_refresh_token(normalized.get("refresh_token"))
        self.auth_label.configure(
            text="Authorization: Connected" if self.authorization_successful else "Authorization: Required"
        )
        success_message = "Google Ads config imported successfully."
        if ids_cleaned:
            success_message += "\nCustomer IDs were cleaned automatically."
        messagebox.showinfo("Config imported", success_message, parent=self)

    def _toggle_secret_visibility(self, entry, button):
        is_hidden = entry.cget("show") == "*"
        entry.configure(show="" if is_hidden else "*")
        button.configure(text="Hide" if is_hidden else "Show")
        entry.focus_set()

    def _enable_entry_clipboard(self, entry, variable, label):
        paste = lambda event: self._paste_into_field(variable, label, entry)
        entry.bind("<Control-v>", paste)
        entry.bind("<Control-V>", paste)
        entry.bind("<Shift-Insert>", paste)
        entry.bind(
            "<Button-3>",
            lambda event: self._show_entry_context_menu(event, variable, label, entry),
        )

    def _paste_into_field(self, variable, label, entry=None):
        try:
            value = self.clipboard_get()
        except tk.TclError as error:
            message = str(error).lower()
            if "selection doesn't exist" in message or "selection does not exist" in message:
                self._set_paste_status("Clipboard is empty.", error=True)
            else:
                self._set_paste_status("Could not read clipboard. Try Ctrl+V.", error=True)
            return "break"

        value = str(value).strip()
        if not value:
            self._set_paste_status("Clipboard is empty.", error=True)
            return "break"

        variable.set(value)
        if entry is not None:
            entry.focus_set()
            entry.icursor("end")
        self._set_paste_status(f"Pasted into {label}.")
        return "break"

    def _set_paste_status(self, message, error=False):
        if hasattr(self, "paste_status") and self.paste_status.winfo_exists():
            self.paste_status.configure(text=message, text_color="#f59e0b" if error else "#22c55e")

    def _show_entry_context_menu(self, event, variable, label, entry):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Paste", command=lambda: self._paste_into_field(variable, label, entry))
        menu.add_command(label="Clear", command=lambda: variable.set(""))
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def save_ads(self, quiet=False):
        if not self.ads_vars:
            return False
        entered = {key: var.get().strip() for key, var in self.ads_vars.items()}
        required = ("developer_token", "client_id", "client_secret", "customer_id")
        if any(not entered[key] for key in required):
            if not quiet:
                messagebox.showerror("Missing information", "Enter Developer Token, Client ID, Client Secret, and Customer ID first.", parent=self)
            return False
        customer_id = self._digits_only(entered.pop("customer_id"))
        try:
            login_customer_id = normalize_login_customer_id(entered.pop("login_customer_id"))
        except ValueError as error:
            if not quiet:
                messagebox.showerror("Invalid Login Customer ID", str(error), parent=self)
            return False
        if login_customer_id:
            entered["login_customer_id"] = login_customer_id
        entered["refresh_token"] = self._load_ads().get("refresh_token", "")
        entered["use_proto_plus"] = True
        save_google_ads_config(get_app_data_google_ads_yaml_path(), entered)
        self._save_customer_id(customer_id)
        if not quiet:
            messagebox.showinfo("Saved", "Google Ads configuration was saved securely in AppData.", parent=self)
        return True

    @staticmethod
    def _save_customer_id(customer_id):
        path = get_settings_path()
        try:
            settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except (OSError, ValueError):
            settings = {}
        settings["customer_id"] = customer_id
        path.write_text(json.dumps(settings, indent=2), encoding="utf-8")

    def authorize(self):
        if not self.save_ads(quiet=True):
            messagebox.showerror("Missing information", "Complete and save all required Google Ads fields first.", parent=self)
            return
        if hasattr(self, "auth_label") and self.auth_label.winfo_exists():
            self.auth_label.configure(text="Authorization: Waiting for browser...")
        if hasattr(self, "ads_message") and self.ads_message.winfo_exists():
            self.ads_message.configure(text="Waiting for Google authorization...", text_color="#9ca3af")
        def task():
            success = reauthorize_google_ads(self)
            self.after(0, lambda: self._authorization_done(success))
        threading.Thread(target=task, daemon=True).start()

    def _authorization_done(self, success):
        self.authorization_successful = bool(success and self._has_authorization())
        if hasattr(self, "auth_label") and self.auth_label.winfo_exists():
            self.auth_label.configure(text="Authorization: Connected" if self.authorization_successful else "Authorization: Error")
        if self.authorization_successful:
            messagebox.showinfo("Authorized", "Google Ads authorization was saved successfully.", parent=self)
        else:
            messagebox.showerror("Authorization failed", "Google Ads authorization could not be completed.", parent=self)

    def _has_authorization(self):
        return is_valid_refresh_token(self._load_ads().get("refresh_token"))

    def _tests(self):
        self._text("Test each connection before finishing setup.")
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=12)
        ctk.CTkButton(row, text="Test Google Sheets", command=self.test_sheets).pack(side="left", padx=(0, 8))
        ctk.CTkButton(row, text="Test Google Ads", command=self.test_ads).pack(side="left", padx=(0, 8))
        ctk.CTkButton(row, text="Test All", fg_color="#7c3aed", command=self.test_all).pack(side="left")
        self.sheets_label = self._text(f"Sheets: {self.sheets_status}")
        self.sheets_message = self._text("")
        self.ads_label = self._text(f"Google Ads authorization: {self.ads_status}")
        self.ads_message = self._text("")
        self.keyword_planner_label = self._text(f"Keyword Planner test: {self.keyword_planner_status}")
        self.keyword_planner_message = self._text("")

        actions = ctk.CTkFrame(self.body, fg_color="transparent")
        actions.pack(fill="x", padx=12, pady=(4, 8))
        ctk.CTkButton(
            actions,
            text="List Accessible Google Ads Accounts",
            command=self.list_accessible_accounts,
        ).pack(side="left", padx=(0, 8))
        self.diagnostics_button = ctk.CTkButton(
            actions,
            text="Show diagnostics",
            fg_color="#374151",
            command=self.toggle_diagnostics,
        )
        self.diagnostics_button.pack(side="left")

        self.error_actions = ctk.CTkFrame(self.body, fg_color="transparent")
        self.back_to_ads_button = ctk.CTkButton(
            self.error_actions,
            text="Back to Google Ads Setup",
            command=self.back_to_ads_setup,
        )
        self.back_to_ads_button.pack(side="left", padx=(0, 8))
        self.reconnect_button = ctk.CTkButton(
            self.error_actions,
            text="Reconnect Google Ads Account",
            fg_color="#7c3aed",
            command=self.authorize,
        )

        self.diagnostics_panel = ctk.CTkFrame(self.body)
        self.diagnostics_text = ctk.CTkLabel(
            self.diagnostics_panel,
            text="No Google Ads error diagnostics are available yet.",
            justify="left",
            anchor="w",
        )
        self.diagnostics_text.pack(fill="x", padx=14, pady=12)

        self.accounts_panel = ctk.CTkFrame(self.body)
        self.accounts_status = ctk.CTkLabel(
            self.accounts_panel,
            text="",
            justify="left",
            anchor="w",
        )
        self.accounts_status.pack(fill="x", padx=14, pady=10)
        if self.last_ads_diagnostic:
            self._show_ads_error_actions(self.last_ads_diagnostic)

    def _run_test(self, kind, function):
        if kind == "sheets":
            self.sheets_status = "Testing..."
            self.sheets_label.configure(text="Sheets: Testing...")
        else:
            self.ads_status = "Testing..."
            self.ads_label.configure(text="Ads: Testing...")
        def task():
            try:
                function()
                status, message, diagnostic = "Connected", "", None
            except Exception as error:
                status = "Error"
                details = self._log_test_exception(f"Test Google {kind.title()}", error)
                if kind == "ads":
                    diagnostic = classify_google_ads_error(error)
                    message = self._exception_message(details)
                else:
                    diagnostic = None
                    text = f"{type(error).__name__} {error}".lower()
                if kind == "sheets" and any(x in text for x in ("permission", "403", "notfound", "not found")):
                    message = self._exception_message(details) + "\nShare your Google Sheet with the service account email as Editor."
                elif kind == "sheets":
                    message = self._exception_message(details)
            self.after(0, lambda: self._test_done(kind, status, message, diagnostic))
        threading.Thread(target=task, daemon=True).start()

    def _prepare_current_values(self, include_sheets=True, include_ads=True):
        if include_sheets:
            service_path = get_app_data_service_account_path()
            if not service_path.exists():
                raise FileNotFoundError("AppData service-account.json is missing.")
            self._save_spreadsheet_id()
        if include_ads:
            if not self.save_ads(quiet=True):
                raise ValueError("Current Google Ads fields are incomplete or invalid.")
            if not get_app_data_google_ads_yaml_path().exists():
                raise FileNotFoundError("AppData google-ads.yaml is missing.")
        self._log_runtime_paths()

    def _log_runtime_paths(self):
        service_path = get_app_data_service_account_path().resolve()
        ads_path = get_app_data_google_ads_yaml_path().resolve()
        LOGGER.info(
            "Setup test runtime: executable=%s; frozen=%s; service_account_path=%s; "
            "service_account_exists=%s; google_ads_path=%s; google_ads_exists=%s; spreadsheet_id_exists=%s",
            sys.executable,
            bool(getattr(sys, "frozen", False)),
            service_path,
            service_path.exists(),
            ads_path,
            ads_path.exists(),
            bool(self.spreadsheet_var.get().strip()),
        )

    def _log_test_exception(self, operation, error):
        details = safe_exception_details(operation, error)
        LOGGER.error(
            "Setup connection failure: operation=%s; exception=%s; message=%s",
            details["operation"], details["exception_type"], details["message"],
        )
        return details

    @staticmethod
    def _exception_message(details):
        return "\n".join((
            f"Failed operation: {details['operation']}",
            f"Exception type: {details['exception_type']}",
            f"Safe message: {details['message']}",
        ))

    def test_sheets(self, prepared=False):
        if not prepared:
            try:
                self._prepare_current_values(include_sheets=True, include_ads=False)
            except Exception as error:
                details = self._log_test_exception("Save current Google Sheets setup", error)
                self._test_done("sheets", "Error", self._exception_message(details))
                return
        def check():
            import gspread
            from google.oauth2.service_account import Credentials
            scopes = ("https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive")
            client = gspread.authorize(Credentials.from_service_account_file(str(get_app_data_service_account_path()), scopes=scopes))
            sheet_id = self._load_spreadsheet_id()
            client.open_by_key(sheet_id.split("/d/")[-1].split("/")[0] if "/d/" in sheet_id else sheet_id)
        self._run_test("sheets", check)

    def test_ads(self, prepared=False):
        if not prepared:
            try:
                self._prepare_current_values(include_sheets=False, include_ads=True)
            except Exception as error:
                details = self._log_test_exception("Save current Google Ads setup", error)
                diagnostic = classify_google_ads_error(error, stage="Config load")
                diagnostic["exception_details"] = details
                self._ads_authorization_failed(diagnostic)
                return
        self.ads_status = "Testing..."
        self.keyword_planner_status = "Not tested"
        self.ads_label.configure(text="Google Ads authorization: Testing...")
        self.keyword_planner_label.configure(text="Keyword Planner test: Not tested")
        self.ads_message.configure(text="")
        self.keyword_planner_message.configure(text="")

        def task():
            stage = "Config load"
            try:
                stage = "Accessible accounts"
                client, response = list_accessible_customers()
                customer_ids = []
                for resource_name in response.resource_names:
                    customer_id = self._customer_id(resource_name)
                    if customer_id != "Not set" and customer_id not in customer_ids:
                        customer_ids.append(customer_id)
            except Exception as error:
                diagnostic = classify_google_ads_error(error, stage=stage)
                diagnostic["exception_details"] = self._log_test_exception("List accessible Google Ads customers", error)
                self.after(0, lambda: self._ads_authorization_failed(diagnostic))
                return

            selected_id = self._safe_ads_config_details()["customer_id"]
            self.after(0, lambda: self._ads_authorization_succeeded(customer_ids, selected_id))
            if selected_id == "Not set" or selected_id not in customer_ids:
                diagnostic = classify_google_ads_error(
                    ValueError("CUSTOMER_NOT_FOUND"), stage="Selected customer"
                )
                self.after(0, lambda: self._keyword_planner_done("Failed", diagnostic))
                return

            try:
                stage = "Keyword Planner request"
                service = client.get_service("KeywordPlanIdeaService")
                request = client.get_type("GenerateKeywordIdeasRequest")
                request.customer_id = selected_id
                request.keyword_seed.keywords.append("test")
                request.keyword_plan_network = client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH
                service.generate_keyword_ideas(request=request)
            except Exception as error:
                diagnostic = classify_google_ads_error(error, stage=stage)
                diagnostic["exception_details"] = self._log_test_exception(
                    "Test Keyword Planner request", error
                )
                self.after(0, lambda: self._keyword_planner_done("Failed", diagnostic))
                return
            self.after(0, lambda: self._keyword_planner_done("Connected", None))

        threading.Thread(target=task, daemon=True).start()

    def _ads_authorization_succeeded(self, customer_ids, selected_id):
        self.ads_status = "Connected"
        self.ads_test_stage = "Accessible accounts"
        self.ads_label.configure(text="Google Ads authorization: Connected")
        self.ads_message.configure(
            text=f"Accessible accounts found: {len(customer_ids)}",
            text_color="#22c55e",
        )
        self.last_ads_diagnostic = None
        self.error_actions.pack_forget()
        self._accessible_accounts_done(customer_ids, None)
        accessible = selected_id in customer_ids
        selected_message = (
            "Selected Customer ID is accessible."
            if accessible else
            "Selected Customer ID is not in the accessible accounts list."
        )
        self.accounts_status.configure(
            text=f"Accessible Google Ads accounts:\n{selected_message}",
            text_color="#22c55e" if accessible else "#f59e0b",
        )

    def _ads_authorization_failed(self, diagnostic):
        self.ads_status = "Failed"
        self.keyword_planner_status = "Not tested"
        self.last_ads_diagnostic = diagnostic
        self.ads_test_stage = diagnostic.get("stage", "Accessible accounts")
        self.ads_label.configure(text="Google Ads authorization: Failed")
        self.keyword_planner_label.configure(text="Keyword Planner test: Not tested")
        details = diagnostic.get("exception_details")
        message = self._exception_message(details) if details else f"Reason: {diagnostic['reason']}\nRecommended fix: {diagnostic['fix']}"
        self.ads_message.configure(
            text=message,
            text_color="#f59e0b",
        )
        self._show_ads_error_actions(diagnostic)

    def _keyword_planner_done(self, status, diagnostic):
        self.keyword_planner_status = status
        self.keyword_planner_label.configure(text=f"Keyword Planner test: {status}")
        if status == "Connected":
            self.keyword_planner_message.configure(
                text="Keyword Planner request was successful.", text_color="#22c55e"
            )
            return
        self.last_ads_diagnostic = diagnostic
        self.ads_test_stage = diagnostic.get("stage", "Keyword Planner request")
        if diagnostic.get("stage") == "Selected customer":
            message = (
                "Google Ads authorization is working, but the selected Customer ID is not in the "
                "accessible accounts list.\nRecommended fix: Try another accessible Customer ID, or "
                "use an active Google Ads account under your Manager Account."
            )
        else:
            message = (
                "Google Ads authorization is working, but the Keyword Planner request failed "
                "for the selected Customer ID.\nRecommended fix: Try another accessible Customer ID, "
                "or use an active Google Ads account under your Manager Account."
            )
        if diagnostic.get("exception_details"):
            message = self._exception_message(diagnostic["exception_details"])
        self.keyword_planner_message.configure(
            text=message,
            text_color="#f59e0b",
        )
        self._show_ads_error_actions(diagnostic)

    def test_all(self):
        try:
            self._prepare_current_values(include_sheets=True, include_ads=True)
        except Exception as error:
            details = self._log_test_exception("Save current setup before Test All", error)
            message = self._exception_message(details)
            self._test_done("sheets", "Error", message)
            diagnostic = classify_google_ads_error(error, stage="Config load")
            diagnostic["exception_details"] = details
            self._ads_authorization_failed(diagnostic)
            return
        self.test_sheets(prepared=True)
        self.test_ads(prepared=True)

    def _test_done(self, kind, status, message, diagnostic=None):
        if kind == "sheets":
            self.sheets_status = status
            self.sheets_label.configure(text=f"Sheets: {status}")
            self.sheets_message.configure(text=message, text_color="#f59e0b" if message else "#9ca3af")
        else:
            self.ads_status = status
            self.ads_label.configure(text=f"Ads: {status}")
            self.last_ads_diagnostic = diagnostic
            self.ads_message.configure(text=message, text_color="#f59e0b" if message else "#22c55e")
            if status == "Connected":
                self.ads_message.configure(text="Google Ads connection was successful.")
                self.error_actions.pack_forget()
                self._update_diagnostics_panel()
            elif diagnostic:
                self._show_ads_error_actions(diagnostic)

    def _show_ads_error_actions(self, diagnostic):
        self.error_actions.pack(fill="x", padx=12, pady=(0, 8))
        if diagnostic.get("oauth_related"):
            self.reconnect_button.pack(side="left")
        else:
            self.reconnect_button.pack_forget()
        self._update_diagnostics_panel()

    def back_to_ads_setup(self):
        self.step = 2
        self.next_button.configure(state="normal")
        self.show_step()

    def toggle_diagnostics(self):
        if self.diagnostics_panel.winfo_manager():
            self.diagnostics_panel.pack_forget()
            self.diagnostics_button.configure(text="Show diagnostics")
            return
        self._update_diagnostics_panel()
        self.diagnostics_panel.pack(fill="x", padx=12, pady=(0, 10))
        self.diagnostics_button.configure(text="Hide diagnostics")

    @staticmethod
    def _customer_id(value):
        digits = "".join(character for character in str(value or "") if character.isdigit())
        return digits or "Not set"

    def _safe_ads_config_details(self):
        try:
            values = load_google_ads_config(get_app_data_google_ads_yaml_path())
        except Exception:
            values = {}
        return {
            "customer_id": self._customer_id(self._load_customer_id()),
            "login_customer_id": self._customer_id(values.get("login_customer_id")),
            "source": "AppData",
        }

    def _update_diagnostics_panel(self):
        if not hasattr(self, "diagnostics_text") or not self.diagnostics_text.winfo_exists():
            return
        diagnostic = self.last_ads_diagnostic
        config = self._safe_ads_config_details()
        if diagnostic:
            category = diagnostic.get("category") or "unknown"
            code = diagnostic.get("code") or "Not available"
            request_id = diagnostic.get("request_id") or "Not available"
        else:
            category = "none"
            code = "Not available"
            request_id = "Not available"
        lines = [
            f"Error category: {category}",
            f"Failed stage: {diagnostic.get('stage', 'Not available') if diagnostic else 'Not available'}",
            f"Technical error code: {code}",
            f"Google Ads request_id: {request_id}",
            f"Current Customer ID: {config['customer_id']}",
            f"Current Login Customer ID: {config['login_customer_id']}",
            f"Active config source: {config['source']}",
        ]
        if diagnostic and diagnostic.get("exception_details"):
            details = diagnostic["exception_details"]
            lines.extend((
                f"Failed operation: {details['operation']}",
                f"Exception type: {details['exception_type']}",
                f"Safe exception message: {details['message']}",
            ))
        self.diagnostics_text.configure(text="\n".join(lines))

    def list_accessible_accounts(self):
        try:
            self._prepare_current_values(include_sheets=False, include_ads=True)
        except Exception as error:
            diagnostic = classify_google_ads_error(error, stage="Config load")
            diagnostic["exception_details"] = self._log_test_exception(
                "Save current Google Ads setup before listing accounts", error
            )
            self._accessible_accounts_done([], diagnostic)
            return
        self.accounts_panel.pack(fill="x", padx=12, pady=(0, 10))
        self._clear_account_rows()
        self.accounts_status.configure(text="Loading accessible Google Ads accounts...", text_color="#9ca3af")

        def task():
            stage = "Config load"
            try:
                stage = "Accessible accounts"
                client, response = list_accessible_customers()
                customer_ids = []
                for resource_name in response.resource_names:
                    customer_id = self._customer_id(resource_name)
                    if customer_id != "Not set" and customer_id not in customer_ids:
                        customer_ids.append(customer_id)
                self.after(0, lambda: self._accessible_accounts_done(customer_ids, None))
            except Exception as error:
                diagnostic = classify_google_ads_error(error, stage=stage)
                diagnostic["exception_details"] = self._log_test_exception(
                    "List accessible Google Ads customers", error
                )
                self.after(0, lambda: self._accessible_accounts_done([], diagnostic))

        threading.Thread(target=task, daemon=True).start()

    def _clear_account_rows(self):
        for widget in self.accounts_panel.winfo_children():
            if widget is not self.accounts_status:
                widget.destroy()

    def _accessible_accounts_done(self, customer_ids, diagnostic):
        self._clear_account_rows()
        if diagnostic:
            self.last_ads_diagnostic = diagnostic
            self.ads_status = "Failed"
            self.ads_label.configure(text="Google Ads authorization: Failed")
            self.ads_message.configure(
                text=f"Reason: {diagnostic['reason']}\nRecommended fix: {diagnostic['fix']}",
                text_color="#f59e0b",
            )
            request_id = diagnostic.get("request_id") or "Not available"
            code = diagnostic.get("code") or "Not available"
            lines = [
                    "Could not list accessible Google Ads accounts.",
                    f"Reason: {diagnostic['reason']}",
                    f"Recommended fix: {diagnostic['fix']}",
                    f"Diagnostic category: {diagnostic['category']}",
                    f"Technical error code: {code}",
                    f"Google Ads request_id: {request_id}",
            ]
            if diagnostic.get("exception_details"):
                lines.append(self._exception_message(diagnostic["exception_details"]))
            self.accounts_status.configure(
                text="\n".join(lines),
                text_color="#f59e0b",
            )
            self._show_ads_error_actions(diagnostic)
            return

        self.accessible_customer_ids = customer_ids
        self.ads_status = "Connected"
        self.ads_test_stage = "Accessible accounts"
        if hasattr(self, "ads_label") and self.ads_label.winfo_exists():
            self.ads_label.configure(text="Google Ads authorization: Connected")
            self.ads_message.configure(
                text=f"Accessible accounts found: {len(customer_ids)}", text_color="#22c55e"
            )
        if not customer_ids:
            self.accounts_status.configure(
                text="No accessible Google Ads accounts were returned for this authorization.",
                text_color="#f59e0b",
            )
            return

        self.accounts_status.configure(text="Accessible Google Ads accounts:", text_color="#22c55e")
        for customer_id in customer_ids:
            row = ctk.CTkFrame(self.accounts_panel, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=(0, 6))
            ctk.CTkLabel(row, text=customer_id, width=160, anchor="w").pack(side="left")
            ctk.CTkButton(
                row,
                text="Copy",
                width=68,
                command=lambda value=customer_id: self.copy_customer_id(value),
            ).pack(side="left")
            ctk.CTkButton(
                row,
                text="Use as Customer ID",
                width=140,
                command=lambda value=customer_id: self.use_customer_id(value),
            ).pack(side="left", padx=(8, 0))

    def copy_customer_id(self, customer_id):
        self.clipboard_clear()
        self.clipboard_append(self._customer_id(customer_id))
        self.accounts_status.configure(text="Customer ID copied.", text_color="#22c55e")

    def use_customer_id(self, customer_id):
        customer_id = self._customer_id(customer_id)
        if "customer_id" in self.ads_vars:
            self.ads_vars["customer_id"].set(customer_id)
        self.accounts_status.configure(
            text=f"Customer ID {customer_id} selected. Go back and save Google Ads Config, then test again.",
            text_color="#22c55e",
        )

    def _finish(self):
        self._text("Setup is ready. Finish will save completion in AppData and open the main app.")
        missing = self._finish_requirements()
        self.finish_state = self._text("Ready to finish." if not missing else "Still needed:\n- " + "\n- ".join(missing), "#22c55e" if not missing else "#f59e0b")
        if not missing and self.keyword_planner_status == "Failed":
            self._text(
                "Keyword Planner test failed for the selected account. You can finish setup, but search "
                "volume features may fail until you choose a valid active customer account.",
                "#f59e0b",
            )
        self.next_button.configure(state="normal" if not missing else "disabled")

    def _finish_requirements(self):
        missing = []
        if not get_app_data_service_account_path().exists(): missing.append("Import service-account.json")
        if not get_app_data_google_ads_yaml_path().exists(): missing.append("Save Google Ads configuration")
        if not self._has_authorization(): missing.append("Authorize Google Ads successfully")
        try:
            path = get_settings_path()
            existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        except Exception:
            missing.append("Allow settings.json to be saved")
        if not missing and not setup_prerequisites_complete():
            missing.append("Save valid credentials, authorization, and Customer ID")
        return missing

    def back(self):
        if self.step > 0:
            self.step -= 1
            self.next_button.configure(state="normal")
            self.show_step()

    def next(self):
        if self.step < 4:
            self.step += 1
            self.next_button.configure(state="normal")
            self.show_step()
            return
        if self._finish_requirements():
            self.show_step()
            return
        path = get_settings_path()
        try:
            settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            settings["setup_complete"] = True
            path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        except Exception as error:
            messagebox.showerror("Could not finish", f"settings.json could not be saved: {error}", parent=self)
            return
        self.destroy()
        if self.finish_callback:
            self.finish_callback()


def open_setup_wizard(parent, authorize_callback=None, finish_callback=None,
                      first_run=False, spreadsheet_id_callback=None):
    return FirstRunSetupWizard(parent, authorize_callback, finish_callback, first_run, spreadsheet_id_callback)
