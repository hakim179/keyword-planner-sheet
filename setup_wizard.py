"""Five-step, first-run setup wizard for the modern GUI."""

import json
import shutil
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
import yaml
from google.ads.googleads.client import GoogleAdsClient

from app_paths import (
    get_app_data_google_ads_yaml_path,
    get_app_data_service_account_path,
    get_settings_path,
)
from google_ads_oauth import is_valid_refresh_token, reauthorize_google_ads


FIELDS = (
    ("developer_token", "Developer Token", True),
    ("client_id", "Client ID", False),
    ("client_secret", "Client Secret", True),
    ("customer_id", "Customer ID", False),
    ("login_customer_id", "Login Customer ID (optional)", False),
)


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
        self.authorization_successful = self._has_authorization()
        self.ads_vars = {}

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
            return yaml.safe_load(get_app_data_google_ads_yaml_path().read_text(encoding="utf-8")) or {}
        except Exception:
            return {}

    def _ads(self):
        self._text("Developer Token comes from Google Ads API Center.\nClient ID and Client Secret come from a Google Cloud OAuth Client.\nCustomer ID is the Google Ads account ID without dashes.\nLogin Customer ID is optional and is usually used for Manager Accounts.")
        current = self._load_ads()
        for key, label, secret in FIELDS:
            ctk.CTkLabel(self.body, text=label).pack(anchor="w", padx=12, pady=(7, 1))
            var = tk.StringVar(value=str(current.get(key) or ""))
            ctk.CTkEntry(self.body, textvariable=var, show="*" if secret else "").pack(fill="x", padx=12)
            self.ads_vars[key] = var
        row = ctk.CTkFrame(self.body, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=16)
        ctk.CTkButton(row, text="Save Google Ads Config", command=self.save_ads).pack(side="left", padx=(0, 10))
        ctk.CTkButton(row, text="Authorize / Reconnect Google Ads Account", command=self.authorize).pack(side="left")
        self.auth_label = self._text("Authorization: Connected" if self.authorization_successful else "Authorization: Required")

    def save_ads(self, quiet=False):
        if not self.ads_vars:
            return False
        entered = {key: var.get().strip() for key, var in self.ads_vars.items()}
        required = ("developer_token", "client_id", "client_secret", "customer_id")
        if any(not entered[key] for key in required):
            if not quiet:
                messagebox.showerror("Missing information", "Enter Developer Token, Client ID, Client Secret, and Customer ID first.", parent=self)
            return False
        entered["customer_id"] = entered["customer_id"].replace("-", "")
        entered["login_customer_id"] = entered["login_customer_id"].replace("-", "")
        entered["refresh_token"] = self._load_ads().get("refresh_token", "")
        entered["use_proto_plus"] = True
        get_app_data_google_ads_yaml_path().write_text(yaml.safe_dump(entered, sort_keys=False), encoding="utf-8")
        if not quiet:
            messagebox.showinfo("Saved", "Google Ads configuration was saved securely in AppData.", parent=self)
        return True

    def authorize(self):
        if not self.save_ads(quiet=True):
            messagebox.showerror("Missing information", "Complete and save all required Google Ads fields first.", parent=self)
            return
        self.auth_label.configure(text="Authorization: Waiting for browser...")
        def task():
            success = reauthorize_google_ads(self)
            self.after(0, lambda: self._authorization_done(success))
        threading.Thread(target=task, daemon=True).start()

    def _authorization_done(self, success):
        self.authorization_successful = bool(success and self._has_authorization())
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
        self.ads_label = self._text(f"Ads: {self.ads_status}")
        self.test_message = self._text("")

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
                status, message = "Connected", ""
            except Exception as error:
                status = "Error"
                text = f"{type(error).__name__} {error}".lower()
                if kind == "sheets" and any(x in text for x in ("permission", "403", "notfound", "not found")):
                    message = "Share your Google Sheet with the service account email as Editor."
                elif kind == "ads" and any(x in text for x in ("developer_token", "developer token", "permission_denied")):
                    message = "Google Ads API is not ready yet. Your developer token may still be pending approval. Check Google Ads API Center."
                else:
                    message = "Connection failed. Check the entered settings and try again."
            self.after(0, lambda: self._test_done(kind, status, message))
        threading.Thread(target=task, daemon=True).start()

    def test_sheets(self):
        def check():
            import gspread
            from google.oauth2.service_account import Credentials
            scopes = ("https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive")
            client = gspread.authorize(Credentials.from_service_account_file(str(get_app_data_service_account_path()), scopes=scopes))
            sheet_id = self.spreadsheet_id_callback().strip() if self.spreadsheet_id_callback else ""
            if sheet_id:
                client.open_by_key(sheet_id.split("/d/")[-1].split("/")[0] if "/d/" in sheet_id else sheet_id)
            else:
                client.list_spreadsheet_files()
        self._run_test("sheets", check)

    def test_ads(self):
        def check():
            client = GoogleAdsClient.load_from_storage(str(get_app_data_google_ads_yaml_path()))
            list(client.get_service("CustomerService").list_accessible_customers().resource_names)
        self._run_test("ads", check)

    def test_all(self):
        self.test_sheets()
        self.test_ads()

    def _test_done(self, kind, status, message):
        if kind == "sheets":
            self.sheets_status = status
            self.sheets_label.configure(text=f"Sheets: {status}")
        else:
            self.ads_status = status
            self.ads_label.configure(text=f"Ads: {status}")
        if message:
            self.test_message.configure(text=message, text_color="#f59e0b")

    def _finish(self):
        self._text("Setup is ready. Finish will save completion in AppData and open the main app.")
        missing = self._finish_requirements()
        self.finish_state = self._text("Ready to finish." if not missing else "Still needed:\n- " + "\n- ".join(missing), "#22c55e" if not missing else "#f59e0b")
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
            settings["setup_completed"] = True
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
