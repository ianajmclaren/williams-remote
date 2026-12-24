#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Williams Remote contributors
# This program comes with ABSOLUTELY NO WARRANTY. See the LICENSE file.
# Williams Remote - Raspberry Pi installer.
# Runs automatically on first boot (from the SD card's boot partition), or by hand:
#   sudo bash /boot/firmware/williams-remote/install.sh
# Safe to run again: it updates the app and keeps your saved TVs and sign-in.
set -uo pipefail
LOG=/var/log/williams-remote-install.log
exec > >(tee -a "$LOG") 2>&1
echo "=== Williams Remote install started $(date) ==="

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST=/opt/williams-remote
APPUSER=williams

fail() { echo "!!! $*"; echo "=== install FAILED $(date) - see $LOG ==="; exit 1; }

# 1. Wait for the internet (Wi-Fi can take a while on first boot)
for i in $(seq 1 90); do
  if curl -sfI --max-time 10 https://deb.debian.org >/dev/null; then echo "Network is up"; break; fi
  [ "$i" = 90 ] && fail "No internet after 15 minutes - check the Wi-Fi name/password set in Raspberry Pi Imager"
  echo "Waiting for network... ($i)"; sleep 10
done

# 2. System packages (aiohttp from Debian, so nothing needs compiling on a Pi Zero)
export DEBIAN_FRONTEND=noninteractive
apt-get update || fail "apt-get update failed"
apt-get install -y python3-venv python3-aiohttp ca-certificates curl xz-utils avahi-daemon openssl \
  || fail "Installing system packages failed"

# 3. Node.js 20+
node_ok() { command -v node >/dev/null && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 20 ]; }
if ! node_ok; then
  if [ "$(uname -m)" = "armv6l" ]; then
    # Original Pi Zero / Zero W: official Node doesn't support this chip, use the community build
    echo "ARMv6 Pi detected - installing Node.js community build"
    NODEVER=$(curl -sf https://unofficial-builds.nodejs.org/download/release/index.json | python3 -c '
import json,sys
for r in json.load(sys.stdin):
    if r["version"].startswith("v20.") and "linux-armv6l" in r["files"]:
        print(r["version"]); break')
    [ -n "$NODEVER" ] || fail "Could not find a Node.js build for this Pi"
    curl -sfL "https://unofficial-builds.nodejs.org/download/release/$NODEVER/node-$NODEVER-linux-armv6l.tar.xz" -o /tmp/node.tar.xz \
      || fail "Node.js download failed"
    tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 && rm -f /tmp/node.tar.xz
  else
    apt-get install -y nodejs npm || fail "Installing Node.js failed"
  fi
fi
node_ok || fail "Node.js 20 or newer is needed (found: $(node -v 2>/dev/null || echo none))"
echo "Node $(node -v)"

# 4. App user and files
id "$APPUSER" >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/$APPUSER --shell /usr/sbin/nologin "$APPUSER"
mkdir -p "$DEST"
# Copy the app, but never overwrite saved TVs/sign-in already on the Pi
for f in server.py feed.mjs package.json requirements.txt start.sh; do cp "$SRC/app/$f" "$DEST/"; done
rm -rf "$DEST/static" && cp -r "$SRC/app/static" "$DEST/static"
for f in tvs.json cookie.txt settings.json background.jpg background.png background.webp; do
  if [ -f "$SRC/app/$f" ]; then
    [ -f "$DEST/$f" ] || cp "$SRC/app/$f" "$DEST/$f"
    rm -f "$SRC/app/$f"   # don't leave secrets on the SD card's open boot partition
  fi
done

# 5. Python + Node dependencies
cd "$DEST"
[ -d .venv ] || python3 -m venv --system-site-packages .venv || fail "Creating Python environment failed"
AIOHTTP_NO_EXTENSIONS=1 YARL_NO_EXTENSIONS=1 MULTIDICT_NO_EXTENSIONS=1 FROZENLIST_NO_EXTENSIONS=1 PROPCACHE_NO_EXTENSIONS=1 \
  .venv/bin/pip install --upgrade pyytlounge truststore || fail "Installing Python packages failed"
npm install --omit=dev --no-audit --no-fund || fail "Installing youtubei.js failed"
chown -R "$APPUSER:$APPUSER" "$DEST"
chmod 600 "$DEST"/tvs.json "$DEST"/cookie.txt "$DEST"/tls_key.pem 2>/dev/null || true

# 6. Start on boot
cp "$SRC/systemd/"*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable williams-feed.service williams-remote.service
systemctl restart williams-feed.service williams-remote.service
systemctl enable --now avahi-daemon >/dev/null 2>&1 || true

touch "$DEST/.installed"
echo "=== Williams Remote installed $(date) ==="
echo "Open http://$(hostname).local on the tablet"
