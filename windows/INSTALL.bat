@echo off
:: ============================================================
::  AgentWorkstation Manager - One-click installer
::  Just DOUBLE-CLICK this file. That's the whole install.
::  Windows will ask for administrator permission (click Yes),
::  then install.ps1 sets up everything automatically:
::  Python 3.12, Node.js LTS, OmniRoute gateway, the Manager,
::  your secret auth token, logon tasks, and the desktop shortcut.
:: ============================================================
title AgentWorkstation Manager - One-click Install
echo.
echo  Starting the Manager installer...
echo  (Windows will ask for administrator permission - click Yes)
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
