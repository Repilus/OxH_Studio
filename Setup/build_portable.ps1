<#
.SYNOPSIS
    OxH Studio 무설치 포터블 패키지(OxH_Studio.exe + .zip) 빌드 스크립트
.EXAMPLE
    .\Setup\build_portable.ps1
    .\Setup\build_portable.ps1 -Version "v0.4" -SkipZip
#>
param(
    [string]$Version = "",
    [switch]$NoConsole,
    [switch]$SkipZip
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$SetupDir = $PSScriptRoot
$RootDir  = Split-Path -Parent $SetupDir
$SpecFile = Join-Path $SetupDir "OxH_Studio.spec"
$DistRoot = Join-Path $RootDir "dist"
$BuildTmp = Join-Path $RootDir "build"
$OutDir   = Join-Path $DistRoot "OxH_Studio"

Set-Location -LiteralPath $RootDir

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  OxH Studio 무설치 포터블 패키지 빌드" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Python 및 PyInstaller 확인
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) {
    throw "Python을 찾을 수 없습니다. PATH를 확인하거나 Setup\00. 최초설치.bat을 먼저 실행하세요."
}

& python -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[!] PyInstaller가 설치되어 있지 않아 자동 설치를 진행합니다..." -ForegroundColor Yellow
    & python -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 설치에 실패했습니다."
    }
}

# 2. 이전 빌드 산출물 정리
if (Test-Path -LiteralPath $OutDir) {
    Remove-Item -LiteralPath $OutDir -Recurse -Force
}

# 3. PyInstaller 빌드 실행
if ($NoConsole) {
    $env:OXH_BUILD_NOCONSOLE = "1"
} else {
    $env:OXH_BUILD_NOCONSOLE = "0"
}

Write-Host "[1/3] PyInstaller(--onedir) 실행 중..." -ForegroundColor Cyan
& python -m PyInstaller --noconfirm --clean --distpath "$DistRoot" --workpath "$BuildTmp" "$SpecFile"
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 빌드에 실패했습니다."
}

# 4. 런타임 외부 리소스 복사 (exe와 같은 폴더에 배치되어야 하는 항목)
Write-Host "[2/3] 웹 UI, 스크립트, 룰북, 설정 파일 복사 중..." -ForegroundColor Cyan

$copyDirs = @("web_ui", "scripts", "rules", "prompts")
foreach ($d in $copyDirs) {
    $src = Join-Path $RootDir $d
    $dst = Join-Path $OutDir $d
    if (Test-Path -LiteralPath $src) {
        Copy-Item -LiteralPath $src -Destination $dst -Recurse -Force
        # __pycache__ 제거
        Get-ChildItem -LiteralPath $dst -Directory -Recurse -Filter "__pycache__" -ErrorAction SilentlyContinue |
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    }
}

$copyFiles = @("workspace_config.json", "README.md", "mcp_server.py")
foreach ($f in $copyFiles) {
    $src = Join-Path $RootDir $f
    if (Test-Path -LiteralPath $src) {
        Copy-Item -LiteralPath $src -Destination (Join-Path $OutDir $f) -Force
    }
}

# 일반 사용자용 초간단 안내 파일 생성
$quickGuide = @"
============================================================
  OxH Studio (무설치 포터블 버전) 빠른 시작 가이드
============================================================

1. 실행 방법
   - 이 폴더 안의 [OxH_Studio.exe]를 더블클릭하세요.
   - Python이나 별도 프로그램 설치 없이 바로 실행되며,
     잠시 후 웹 브라우저(http://127.0.0.1:8000)가 자동으로 열립니다.
   - 종료할 때는 함께 열린 검은색 상태 창을 닫아 주세요.

2. 데이터 폴더(OxH_Studio_Data) 연결 방법
   - 기본값: 이 폴더(OxH_Studio)와 같은 위치(옆 폴더)에
     [OxH_Studio_Data] 폴더가 있으면 자동으로 연결됩니다.
     (없으면 최초 실행 시 빈 데이터 폴더가 자동 생성됩니다.)
   - 다른 경로에 있는 데이터 폴더를 쓰려면, 이 폴더에
     [workspace_config.local.json] 파일을 만들고 아래처럼 적어 주세요.
     {
       "workspace_dir": "D:/MyData/OxH_Studio_Data"
     }

3. 글꼴 안내 (제안서 PPTX 생성 시)
   - 제안서 레이아웃이 깨지지 않도록 Windows에 Pretendard, Jost 글꼴을
     설치해 두시는 것을 권장합니다.

4. 주의사항
   - [OxH_Studio.exe] 파일만 바탕화면으로 복사(이동)하면 실행되지 않습니다.
     바탕화면에 두시려면 우클릭 → '바로 가기 만들기'로 연결해 주세요.
============================================================
"@
Set-Content -LiteralPath (Join-Path $OutDir "_사용방법_먼저읽어주세요.txt") -Value $quickGuide -Encoding UTF8

# 5. 배포용 ZIP 생성
if (-not $SkipZip) {
    Write-Host "[3/3] 배포용 ZIP 압축 파일 생성 중..." -ForegroundColor Cyan
    $verSuffix = if ($Version) { "_$Version" } else { "_" + (Get-Date -Format "yyyyMMdd") }
    $zipPath = Join-Path $DistRoot "OxH_Studio_Portable$verSuffix.zip"
    if (Test-Path -LiteralPath $zipPath) {
        Remove-Item -LiteralPath $zipPath -Force
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $OutDir,
        $zipPath,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $true
    )
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host "  [완료] 포터블 패키지 빌드가 완료되었습니다!" -ForegroundColor Green
    Write-Host "  • 실행 폴더 : $OutDir" -ForegroundColor Green
    Write-Host "  • 배포 ZIP  : $zipPath" -ForegroundColor Green
    Write-Host "============================================================" -ForegroundColor Green
} else {
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Green
    Write-Host "  [완료] 포터블 실행 폴더 빌드가 완료되었습니다!" -ForegroundColor Green
    Write-Host "  • 실행 폴더 : $OutDir" -ForegroundColor Green
    Write-Host "============================================================" -ForegroundColor Green
}
