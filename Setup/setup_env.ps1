$ErrorActionPreference = "Continue"
Set-Location -LiteralPath $PSScriptRoot

Write-Host "========================================================" -ForegroundColor Cyan
Write-Host " [1/4] Checking Python 3.10+ Installation..." -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan

function Find-PythonExe {
    $candidates = @(
        "$env:LocalAppData\Programs\Python\Python312\python.exe",
        "$env:LocalAppData\Programs\Python\Python311\python.exe",
        "$env:LocalAppData\Programs\Python\Python310\python.exe",
        "C:\Program Files\Python312\python.exe",
        "C:\Program Files\Python311\python.exe",
        "C:\Program Files\Python310\python.exe"
    )
    foreach ($p in $candidates) {
        if (Test-Path -LiteralPath $p) { return $p }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and ($cmd.Source -notlike "*WindowsApps*")) {
        return $cmd.Source
    }
    return $null
}

$pyExe = Find-PythonExe

if (-not $pyExe) {
    Write-Host "[!] Python not found. Installing Python 3.12 (User Scope)..." -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --scope user --custom "InstallAllUsers=0 PrependPath=1 Include_launcher=0" --accept-package-agreements --accept-source-agreements
    $pyExe = Find-PythonExe
}

if (-not $pyExe) {
    Write-Host "[!] Winget unavailable. Downloading official Python 3.12 installer..." -ForegroundColor Yellow
    $installer = Join-Path $env:TEMP "python_setup.exe"
    Invoke-WebRequest -Uri "https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe" -OutFile $installer
    Start-Process -FilePath $installer -ArgumentList "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=0" -Wait
    Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue
    $pyExe = Find-PythonExe
}

if (-not $pyExe) {
    Write-Host "[ERROR] Could not install or locate Python automatically." -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

Write-Host "[OK] Python Ready: $pyExe" -ForegroundColor Green
& $pyExe --version

Write-Host ""
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host " [2/4] Updating User PATH and .py Association..." -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan

$pyDir = Split-Path -Parent $pyExe
$scriptsDir = Join-Path $pyDir "Scripts"
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $userPath) { $userPath = "" }
if ($userPath -notlike "*$pyDir*") {
    $newPath = ($userPath.TrimEnd(';') + ";$pyDir;$scriptsDir").TrimStart(';')
    [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    Write-Host "[OK] Added Python to User PATH." -ForegroundColor Green
} else {
    Write-Host "[OK] Python is already in User PATH." -ForegroundColor Green
}

New-Item -Path "HKCU:\Software\Classes\.py" -Force | Out-Null
Set-ItemProperty -Path "HKCU:\Software\Classes\.py" -Name "(Default)" -Value "Python.File"
New-Item -Path "HKCU:\Software\Classes\Python.File\shell\open\command" -Force | Out-Null
Set-ItemProperty -Path "HKCU:\Software\Classes\Python.File\shell\open\command" -Name "(Default)" -Value "`"$pyExe`" `"%1`" %*"
Write-Host "[OK] Registered .py association in User Registry." -ForegroundColor Green

Write-Host ""
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host " [3/4] Installing Packages from requirements.txt..." -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan

$reqFile = Join-Path $PSScriptRoot "requirements.txt"
if (-not (Test-Path -LiteralPath $reqFile)) {
    $reqFile = Join-Path (Split-Path -Parent $PSScriptRoot) "requirements.txt"
}

$wheelDir = Join-Path $PSScriptRoot "wheels"
$hasWheels = (Test-Path -LiteralPath $wheelDir) -and ((Get-ChildItem -LiteralPath $wheelDir -Filter "*.whl" -ErrorAction SilentlyContinue).Count -gt 0)

if ($hasWheels) {
    Write-Host "[Offline Mode] Installing from local wheels folder..." -ForegroundColor Yellow
    & $pyExe -m pip install --no-index --find-links="$wheelDir" -r "$reqFile"
} else {
    Write-Host "[Online Mode] Installing packages from PyPI..." -ForegroundColor Yellow
    & $pyExe -m pip install -r "$reqFile"
}

if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Package installation failed. Check logs above." -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

Write-Host ""
Write-Host "========================================================" -ForegroundColor Cyan
Write-Host " [4/4] Verifying All 9 Required Modules..." -ForegroundColor Cyan
Write-Host "========================================================" -ForegroundColor Cyan

& $pyExe -c "import openpyxl, pptx, PIL, lxml, win32com.client, fastapi, uvicorn, multipart, pypdf; print('[VERIFIED] All 9 required modules loaded successfully!')"

if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERROR] Module import verification failed!" -ForegroundColor Red
    Read-Host "Press Enter to exit"
    exit 1
}

Write-Host ""
Write-Host "========================================================" -ForegroundColor Green
Write-Host " [ALL DONE] Setup is 100% complete!" -ForegroundColor Green
Write-Host "========================================================" -ForegroundColor Green
Read-Host "Press Enter to close"