[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$AppName = "Keyword Planner Sheet"
$EntryFile = Join-Path $ProjectRoot "modern_gui.py"
$IconFile = Join-Path $ProjectRoot "app_icon.ico"
$DistApp = Join-Path (Join-Path $ProjectRoot "dist") $AppName

if (-not (Test-Path -LiteralPath $EntryFile -PathType Leaf)) {
    throw "Main entry file was not found: $EntryFile"
}
if (-not (Test-Path -LiteralPath $IconFile -PathType Leaf)) {
    throw "Application icon was not found: $IconFile"
}

foreach ($folderName in @("build", "dist", "installer-output")) {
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
    & python -m PyInstaller `
        --noconsole `
        --onedir `
        --clean `
        --name $AppName `
        --icon $IconFile `
        --collect-all customtkinter `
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
