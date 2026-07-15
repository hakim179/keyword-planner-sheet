# Windows packaging

The packaged application starts from `modern_gui.py`. Credentials and user settings are not bundled; the installed application creates them under `%APPDATA%\Keyword Planner Sheet\` through the First Run Setup Wizard.

## Build the EXE

Requirements: Windows, Python, the packages in `requirements.txt`, and PowerShell.

From the project folder, run:

```powershell
python -m pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File .\build_release.ps1
```

The executable is created at:

```text
dist\Keyword Planner Sheet\Keyword Planner Sheet.exe
```

The script deletes old `build`, `dist`, and `installer-output` folders, runs PyInstaller in `onedir` mode, copies the icon, and blocks the release if a forbidden credential or backup filename is found in `dist`.

## Build the installer

Install [Inno Setup 6](https://jrsoftware.org/isinfo.php). After building the EXE, run this from the project folder in PowerShell:

```powershell
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" ".\installer\KeywordPlannerSheet.iss"
```

The final installer is created at:

```text
installer-output\KeywordPlannerSheetSetup-1.0.0.exe
```

## Test on a clean Windows machine

1. Copy only `KeywordPlannerSheetSetup-1.0.0.exe` to a Windows test machine or Windows Sandbox.
2. Confirm `%APPDATA%\Keyword Planner Sheet\` does not already exist.
3. Run the installer and check that the desktop shortcut is selected by default.
4. Finish installation and select **Launch Keyword Planner Sheet**.
5. Confirm the full First Run Setup Wizard appears before the main dashboard.
6. Import test credentials created specifically for testing; never use release-team production credentials.
7. Complete authorization, test both connections, and finish setup.
8. Close and reopen the app from both Desktop and Start Menu shortcuts.
9. Uninstall it from Windows Settings and confirm the program files are removed. AppData may remain intentionally so an uninstall does not destroy user credentials without consent.

## Security checklist before release

- Run `build_release.ps1` and confirm its sensitive-file scan passes.
- Inspect the final `dist\Keyword Planner Sheet\` folder and installer contents.
- Confirm none of these are present: `google-ads.yaml`, `service-account.json`, `oauth-client.json`, `settings.json`, local backup files, `*.bak`, or `*.log`.
- Confirm `KEYWORD_PLANNER_DEV_MODE` is not set on the test or user machine.
- Confirm the app writes credentials only to `%APPDATA%\Keyword Planner Sheet\`.
- Confirm no credentials or tokens appear in application messages or logs.
- Build from a clean source copy and rotate any credential that was ever committed or shared.
