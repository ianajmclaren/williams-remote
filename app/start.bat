@echo off
REM SPDX-License-Identifier: GPL-3.0-or-later
REM Copyright (C) 2026 The Williams Remote contributors
REM Williams Remote - start on Windows
cd /d "%~dp0"
start "Williams Remote feed" cmd /k node feed.mjs
python server.py
