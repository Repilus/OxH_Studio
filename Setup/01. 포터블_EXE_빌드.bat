@echo off
chcp 65001 > nul
title OxH Studio 포터블 EXE 빌드
echo.
echo [OxH Studio] 무설치 포터블 패키지 빌드를 시작합니다...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_portable.ps1"
echo.
pause
