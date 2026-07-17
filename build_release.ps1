[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$AppName = "Keyword Planner Sheet"
$EntryFile = Join-Path $ProjectRoot "packaged_entry.py"
$IconFile = Join-Path $ProjectRoot "app_icon.ico"
$DistApp = Join-Path (Join-Path $ProjectRoot "dist") $AppName
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$PythonExe = if (Test-Path -LiteralPath $VenvPython -PathType Leaf) { $VenvPython } else { "python" }
$HooksDir = Join-Path $ProjectRoot "pyinstaller_hooks"
$PythonRoot = (& $PythonExe -c "import sys; print(sys.base_prefix)").Trim()
$TclRoot = Join-Path $PythonRoot "tcl"
$TclLibrary = Join-Path $TclRoot "tcl8.6"
$TkLibrary = Join-Path $TclRoot "tk8.6"
$TkinterSource = Join-Path $PythonRoot "Lib\tkinter"

if (-not (Test-Path -LiteralPath $EntryFile -PathType Leaf)) {
    throw "Main entry file was not found: $EntryFile"
}
if (-not (Test-Path -LiteralPath $IconFile -PathType Leaf)) {
    throw "Application icon was not found: $IconFile"
}
if (-not (Test-Path -LiteralPath (Join-Path $TclLibrary "init.tcl") -PathType Leaf)) {
    throw "Tcl library was not found or is incomplete: $TclLibrary"
}
if (-not (Test-Path -LiteralPath (Join-Path $TkLibrary "tk.tcl") -PathType Leaf)) {
    throw "Tk library was not found or is incomplete: $TkLibrary"
}

& $PythonExe -c "from google.ads.googleads.v24.services.services.customer_service.client import CustomerServiceClient; from google.ads.googleads.v24.services.services.keyword_plan_idea_service.client import KeywordPlanIdeaServiceClient; print('Google Ads v24 build preflight passed.')"
if ($LASTEXITCODE -ne 0) {
    throw "Google Ads v24 build preflight failed. Build stopped before packaging."
}

foreach ($folderName in @("build", "dist")) {
    $target = Join-Path $ProjectRoot $folderName
    $resolvedParent = (Resolve-Path -LiteralPath (Split-Path -Parent $target)).Path
    if ($resolvedParent -ne $ProjectRoot) {
        throw "Refusing to remove a folder outside the project: $target"
    }
    if (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Recurse -Force
    }
}

Push-Location $ProjectRoot
try {
    & $PythonExe -m PyInstaller `
        --noconsole `
        --onedir `
        --clean `
        --name $AppName `
        --icon $IconFile `
        --additional-hooks-dir $HooksDir `
        --collect-all customtkinter `
        --collect-submodules google.ads.googleads.v24 `
        --collect-data google.ads.googleads `
        --copy-metadata google-ads `
        --hidden-import tkinter `
        --hidden-import tkinter.filedialog `
        --hidden-import tkinter.scrolledtext `
        --hidden-import tkinter.ttk `
        --hidden-import _tkinter `
        --add-data "${TclLibrary};_tcl_data" `
        --add-data "${TkLibrary};_tk_data" `
        --add-data "${TkinterSource};tkinter" `
        $EntryFile

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }

    Copy-Item -LiteralPath $IconFile -Destination (Join-Path $DistApp "app_icon.ico") -Force

    $forbiddenNames = @(
        "google-ads.yaml",
        "service-account.json",
        "oauth-client.json",
        "settings.json",
        "google-ads-local-backup.yaml",
        "service-account-local-backup.json",
        "oauth-client-local-backup.json",
        "settings-local-backup.json"
    )
    $unsafeFiles = Get-ChildItem -LiteralPath $DistApp -Recurse -File | Where-Object {
        ($forbiddenNames -contains $_.Name) -or
        ($_.Name -like "*local-backup*") -or
        ($_.Extension -in @(".bak", ".log"))
    }
    if ($unsafeFiles) {
        $unsafeList = ($unsafeFiles.FullName -join [Environment]::NewLine)
        throw "Release blocked because sensitive files were found:`n$unsafeList"
    }

    $ExePath = Join-Path $DistApp "$AppName.exe"
    if (-not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
        throw "Expected executable was not created: $ExePath"
    }
    Write-Host "Build completed successfully."
    Write-Host "EXE created at: $ExePath"
}
finally {
    Pop-Location
}
