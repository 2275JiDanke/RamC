@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0verify_l2_admin.ps1" -Elevate
