#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Williams Remote contributors
# This program comes with ABSOLUTELY NO WARRANTY. See the LICENSE file.
# Williams Remote - start on Mac / Linux / Raspberry Pi
cd "$(dirname "$0")"
[ -d .venv ] && source .venv/bin/activate
node feed.mjs &
FEED_PID=$!
trap 'kill $FEED_PID 2>/dev/null' EXIT
python3 server.py
