# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The Williams Remote contributors
# This program comes with ABSOLUTELY NO WARRANTY. See the LICENSE file.
"""
Williams Remote - main server.

- Talks to the YouTube app on the TV (same link as "Link with TV code").
- Serves the iPad page from ./static.
- Asks the feed helper (feed.mjs) for "watch next" suggestions and playlists.
- Plays playlists in order: while one is running it turns the TV's autoplay off
  and moves to the next video itself when one finishes.

Run:  python server.py     then open http://<this-computer-ip>:8765 on the iPad.
"""

import asyncio
import json
import logging
import logging.handlers
import time
import os
import html
import re
import socket
import ssl
import subprocess
import uuid
from pathlib import Path

# Use the computer's own trusted certificates (macOS Keychain / Windows store).
# Fixes "CERTIFICATE_VERIFY_FAILED" with python.org builds and on networks that inspect HTTPS.
try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

from aiohttp import ClientSession, ClientTimeout, web
from pyytlounge import EventListener, YtLoungeApi

HERE = Path(__file__).parent
TVS_FILE = HERE / "tvs.json"               # saved TVs (created after pairing)
LEGACY_AUTH = HERE / "tv_link.json"        # older single-TV file, imported once
STATIC = HERE / "static"
PORT = int(os.environ.get("WR_PORT", "8765"))
TLS_PORT = int(os.environ.get("WR_TLS_PORT", "8766"))   # HTTPS, used for the setup page
CERT_FILE = HERE / "tls_cert.pem"
KEY_FILE = HERE / "tls_key.pem"
SETTINGS_FILE = HERE / "settings.json"     # shortcuts + recent searches
FEED_URL = os.environ.get("WR_FEED_URL", "http://127.0.0.1:3001")
DEFAULT_REMOTE_NAME = "TV Remote"      # until the family sets their own, e.g. "Sam's Remote"


def remote_name():
    """The name the family chose (setup page or first link). Shown on the tablet and the TV."""
    return clean(load_settings().get("remote_name"), 40) or DEFAULT_REMOTE_NAME
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")

# YouTube player states
ENDED, PLAYING, PAUSED, BUFFERING = 0, 1, 2, 3

LOG_FILE = HERE / "williams-remote.log"
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.StreamHandler(),
              logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2)])


class _QuietAccess(logging.Filter):
    """Don't log the iPad's status check every 2 seconds (or thumbnails/static files)."""
    def filter(self, record):
        msg = record.getMessage()
        return not any(p in msg for p in ('"GET /api/status', '"GET /static/', '"GET /background'))


logging.getLogger("aiohttp.access").addFilter(_QuietAccess())
log = logging.getLogger("williams-remote")

# What the TV is doing right now (filled in by the listener)
state = {
    "video_id": None,
    "state": None,
    "current_time": 0.0,
    "duration": 0.0,
    "connected": False,
}

# Playlist being played in order (None when just playing single videos)
queue = None   # {"list_id", "title", "ids": [...], "index": int}
autoplay_was_turned_off = False
paired_event = None   # created at startup
APP = {}       # holds the lounge api for the listener


def norm_state(value):
    """pyytlounge may give an int, a string or an enum - turn it into an int."""
    value = getattr(value, "value", value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class TvListener(EventListener):
    async def now_playing_changed(self, event):
        vid = getattr(event, "video_id", None)
        if vid and vid != state["video_id"]:
            log.info("Now playing: %s", vid)
            state["video_id"] = vid
            on_video_changed(vid)
        self._update(event)

    async def playback_state_changed(self, event):
        self._update(event)

    def _update(self, event):
        st = norm_state(getattr(event, "state", None))
        if st is not None:
            previous = state["state"]
            state["state"] = st
            if st == ENDED and previous != ENDED and queue:
                asyncio.create_task(advance_queue(reason="video ended"))
        ct = getattr(event, "current_time", None)
        if ct is not None:
            state["current_time"] = float(ct or 0)
        du = getattr(event, "duration", None)
        if du:
            state["duration"] = float(du)

    async def disconnected(self, event):
        log.warning("TV link disconnected")
        state["connected"] = False


# ---------- playlist queue ----------

def on_video_changed(vid):
    """If someone picks something else on the TV, stop following the playlist."""
    global queue
    if not queue:
        return
    if vid in queue["ids"]:
        queue["index"] = queue["ids"].index(vid)
    else:
        log.info("Left the playlist (now playing %s)", vid)
        queue = None
        asyncio.create_task(restore_autoplay())


async def set_autoplay(enabled):
    api = APP.get("api")
    if api is None or not hasattr(api, "set_auto_play_mode"):
        return False
    try:
        return bool(await api.set_auto_play_mode(enabled))
    except Exception as e:  # noqa: BLE001
        log.warning("Could not change autoplay: %s", e)
        return False


async def restore_autoplay():
    global autoplay_was_turned_off
    if autoplay_was_turned_off:
        autoplay_was_turned_off = False
        await set_autoplay(True)


async def start_queue(list_id, title, ids, index):
    global queue, autoplay_was_turned_off
    queue = {"list_id": list_id, "title": title, "ids": ids, "index": index}
    if not autoplay_was_turned_off and await set_autoplay(False):
        autoplay_was_turned_off = True


async def stop_queue():
    global queue
    queue = None
    await restore_autoplay()


_advancing = None     # created at startup


async def advance_queue(reason="", step=1):
    """Play the next (or previous) video in the playlist."""
    global queue
    async with _advancing:
        if not queue:
            return False
        new_index = queue["index"] + step
        if not 0 <= new_index < len(queue["ids"]):
            log.info("Playlist finished")
            await stop_queue()
            return False
        api = APP.get("api")
        if api is None:
            return False
        queue["index"] = new_index
        vid = queue["ids"][new_index]
        log.info("Playlist %s -> %d/%d %s", reason, new_index + 1, len(queue["ids"]), vid)
        await ensure_connected(api)
        ok = await api.play_video(vid)
        if ok:
            state["video_id"] = vid
            state["current_time"] = 0.0
        return bool(ok)


# ---------- TV link ----------

def write_tvs(data):
    TVS_FILE.write_text(json.dumps(data, indent=1))
    try:
        os.chmod(TVS_FILE, 0o600)
    except OSError:
        pass


def load_tvs():
    """{"active": id|None, "tvs": [{"id", "name", "auth"}]}"""
    if TVS_FILE.exists():
        try:
            data = json.loads(TVS_FILE.read_text())
            data.setdefault("tvs", [])
            data.setdefault("active", None)
            return data
        except Exception as e:  # noqa: BLE001
            log.error("Could not read %s: %s", TVS_FILE.name, e)
    data = {"active": None, "tvs": []}
    if LEGACY_AUTH.exists():                 # carry over the TV linked before this update
        try:
            auth = json.loads(LEGACY_AUTH.read_text())
            data = {"active": "tv1", "tvs": [{"id": "tv1", "name": "Living room TV", "auth": auth}]}
            write_tvs(data)
            log.info("Imported existing TV link as 'Living room TV'")
        except Exception as e:  # noqa: BLE001
            log.error("Could not import %s: %s", LEGACY_AUTH.name, e)
    return data


def find_tv(data, tv_id):
    return next((t for t in data["tvs"] if t["id"] == tv_id), None)


def save_auth(api, tv_id):
    """Store refreshed tokens for this TV."""
    data = load_tvs()
    tv = find_tv(data, tv_id)
    if tv:
        tv["auth"] = api.store_auth_state()
        write_tvs(data)


async def lounge_loop(app):
    """Keep a live connection to YouTube on the TV, reconnecting forever."""
    async with YtLoungeApi(remote_name(), TvListener()) as api:
        APP["api"] = api
        data = load_tvs()
        tv = find_tv(data, data["active"])
        tv_id = tv["id"] if tv else None
        APP["tv_name"] = tv["name"] if tv else None
        if tv:
            try:
                api.load_auth_state(tv["auth"])
                paired_event.set()
                log.info("Using TV: %s", tv["name"])
            except Exception as e:  # noqa: BLE001
                log.error("Saved link for %s is unreadable: %s", tv["name"], e)

        while True:
            if not api.linked():
                log.info("Not linked to a TV yet - open the iPad page and enter the TV code.")
                await paired_event.wait()
            try:
                if await api.refresh_auth():
                    save_auth(api, tv_id)
                if not await api.connect():
                    raise RuntimeError("connect() returned False - is YouTube open on the TV?")
                state["connected"] = True
                log.info("Connected to YouTube on the TV")
                if queue:  # reconnected mid-playlist: keep autoplay off
                    await set_autoplay(False)
                await api.subscribe()          # runs until the link drops
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("TV link problem: %s", e)
            state["connected"] = False
            await asyncio.sleep(5)


# ---------- helpers ----------

def api_or_503(request):
    api = APP.get("api")
    if api is None or not api.linked():
        raise web.HTTPServiceUnavailable(text="Not linked to the TV yet")
    return api


async def ensure_connected(api):
    if not api.connected():
        await api.connect()


async def feed_get(request, path, params):
    session: ClientSession = request.app["http"]
    try:
        async with session.get(f"{FEED_URL}{path}", params=params) as r:
            return web.json_response(await r.json(), status=r.status)
    except Exception as e:  # noqa: BLE001
        log.warning("Feed helper not reachable: %s", e)
        return web.json_response({"error": "Feed helper not running (node feed.mjs)"}, status=502)


# ---------- HTTP handlers ----------

def render_page(filename):
    page = (STATIC / filename).read_text(encoding="utf-8")
    return web.Response(text=page.replace("{{APP_NAME}}", html.escape(remote_name())),
                        content_type="text/html", charset="utf-8")


async def index(request):
    return render_page("index.html")


async def manifest(request):
    name = remote_name()
    return web.json_response({
        "name": name, "short_name": name[:15], "start_url": "/", "scope": "/",
        "display": "standalone", "orientation": "any",
        "background_color": "#101114", "theme_color": "#101114",
        "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"}],
    })


def is_private_channel(request):
    """True for HTTPS, or when the browser is on this same computer."""
    return request.secure or request.remote in ("127.0.0.1", "::1")


async def setup_page(request):
    if not is_private_channel(request):
        host = (request.host or "").split(":")[0]
        port = "" if TLS_PORT == 443 else f":{TLS_PORT}"
        raise web.HTTPFound(f"https://{host}{port}/setup")
    return render_page("setup.html")


# ---------- shortcuts, recent searches, search ----------

DEFAULT_SETTINGS = {"shortcuts": [], "recent": [], "theme": "midnight", "tile": "medium", "remote_name": ""}


def load_settings():
    try:
        data = json.loads(SETTINGS_FILE.read_text())
    except FileNotFoundError:
        data = {}
    except Exception as e:  # noqa: BLE001
        log.error("Could not read %s: %s", SETTINGS_FILE.name, e)
        data = {}
    return {**DEFAULT_SETTINGS, **data}


def save_settings(data):
    SETTINGS_FILE.write_text(json.dumps(data, indent=1))


def clean(text, n):
    return " ".join(str(text or "").split())[:n]


async def get_settings(request):
    data = load_settings()
    bg = background_file()
    data["custom_background"] = f"/background?v={int(bg.stat().st_mtime)}" if bg else None
    return web.json_response(data)


THEMES = {"midnight", "ocean", "space", "forest", "sunset", "candy", "alphabet", "custom"}
TILE_SIZES = {"small", "medium", "large"}
BG_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}


def background_file():
    for ext in (".jpg", ".png", ".webp", ".heic"):
        f = HERE / f"background{ext}"
        if f.exists():
            return f
    return None


async def set_appearance(request):
    body = await request.json()
    data = load_settings()
    if body.get("theme") in THEMES:
        data["theme"] = body["theme"]
    if body.get("tile") in TILE_SIZES:
        data["tile"] = body["tile"]
    if "remote_name" in body:
        data["remote_name"] = clean(body.get("remote_name"), 40)
    save_settings(data)
    return web.json_response({"ok": True})


async def upload_background(request):
    """Body is the raw image file (sent by the setup page)."""
    ctype = (request.content_type or "").lower()
    if ctype not in BG_TYPES:
        return web.json_response({"ok": False, "error": "Use a JPEG, PNG or WebP picture."}, status=400)
    raw = await request.content.read(12_000_001)
    if len(raw) > 12_000_000:
        return web.json_response({"ok": False, "error": "Picture is too big (max 12 MB)."}, status=400)
    old = background_file()
    if old:
        old.unlink()
    (HERE / f"background{BG_TYPES[ctype]}").write_bytes(raw)
    data = load_settings()
    data["theme"] = "custom"
    save_settings(data)
    log.info("New custom background saved (%d KB)", len(raw) // 1024)
    return web.json_response({"ok": True})


async def background(request):
    f = background_file()
    if not f:
        raise web.HTTPNotFound()
    return web.FileResponse(f, headers={"Cache-Control": "max-age=31536000"})


async def set_shortcuts(request):
    body = await request.json()
    out = []
    for sc in body.get("shortcuts", [])[:16]:
        label, query = clean(sc.get("label"), 24), clean(sc.get("query"), 100)
        if query:
            out.append({"label": label or query[:24], "query": query})
    data = load_settings()
    data["shortcuts"] = out
    save_settings(data)
    return web.json_response({"ok": True, "shortcuts": out})


async def clear_recent(request):
    data = load_settings()
    data["recent"] = []
    save_settings(data)
    return web.json_response({"ok": True})


def remember_search(q):
    data = load_settings()
    recent = [r for r in data["recent"] if r.lower() != q.lower()]
    data["recent"] = ([q] + recent)[:12]
    save_settings(data)


async def search(request):
    q = clean(request.query.get("q"), 100)
    if not q:
        return web.json_response({"items": [], "has_more": False})
    params = {"q": q}
    if request.query.get("more"):
        params["more"] = "1"
    elif request.query.get("record"):
        remember_search(q)
    return await feed_get(request, "/search", params)


async def suggest(request):
    return await feed_get(request, "/suggest", {"q": clean(request.query.get("q"), 100)})


async def home(request):
    params = {"more": "1"} if request.query.get("more") else {}
    return await feed_get(request, "/home", params)


COOKIE_FILE = HERE / "cookie.txt"


async def account(request):
    return await feed_get(request, "/status", {})


def extract_cookie(text):
    """Accept the bare cookie value, a 'cookie: ...' line, or a whole 'Copy as cURL' command."""
    text = text.strip()
    if text.lower().startswith("curl"):
        m = (re.search(r"""(?:-b|--cookie)\s+(['"])(.*?)\1""", text, re.S)
             or re.search(r"""-H\s+(['"])cookie:\s*(.*?)\1""", text, re.S | re.I))
        text = m.group(2) if m else ""
    text = " ".join(text.split())
    if text.lower().startswith("cookie:"):
        text = text[7:].strip()
    return text


async def set_cookie(request):
    """Save (or clear) the YouTube sign-in cookie. The cookie is never sent back out."""
    if not is_private_channel(request):
        return web.json_response({"ok": False, "error": "Open the setup page over https:// to save the sign-in."}, status=403)
    body = await request.json()
    cookie = extract_cookie(str(body.get("cookie", "")))
    if not cookie:
        try:
            COOKIE_FILE.unlink()
        except FileNotFoundError:
            pass
        log.info("Signed out (cookie removed)")
    else:
        if "SID=" not in cookie or len(cookie) > 20000:
            return web.json_response({"ok": False, "error": "That doesn't look like a YouTube cookie - copy the whole cookie value."}, status=400)
        COOKIE_FILE.write_text(cookie + "\n")
        try:
            os.chmod(COOKIE_FILE, 0o600)
        except OSError:
            pass
        log.info("Saved new YouTube cookie")
    await feed_get(request, "/reload", {})
    return await feed_get(request, "/status", {})


async def status(request):
    api = APP.get("api")
    q = None
    if queue:
        q = {"list_id": queue["list_id"], "title": queue["title"],
             "index": queue["index"], "total": len(queue["ids"])}
    ui = max(file_version(STATIC / "index.html"), file_version(STATIC / "bg-alphabet.svg"))
    look = max(file_version(SETTINGS_FILE), file_version(background_file()) if background_file() else 0)
    return web.json_response({"linked": bool(api and api.linked()), "queue": q,
                              "tv_name": APP.get("tv_name"), "ui_version": ui, "settings_version": look, **state})


async def pair(request):
    body = await request.json()
    code = "".join(ch for ch in str(body.get("code", "")) if ch.isdigit())
    if len(code) < 8:
        return web.json_response({"ok": False, "error": "Enter the full TV code"}, status=400)
    chosen = clean(body.get("remote_name"), 40)
    if chosen:
        data = load_settings()
        data["remote_name"] = chosen
        save_settings(data)
    name = " ".join(str(body.get("name", "")).split())[:40]
    # Pair with a fresh client so this works both first time and when adding TVs.
    try:
        async with YtLoungeApi(remote_name()) as tmp:
            ok = await tmp.pair(code)
            if ok:
                auth = tmp.store_auth_state()
                data = load_tvs()
                same = next((t for t in data["tvs"]
                             if t.get("auth", {}).get("screenId") == auth.get("screenId")), None)
                if same:                      # re-linking a TV we already know
                    same["auth"] = auth
                    if name:
                        same["name"] = name
                    data["active"] = same["id"]
                else:
                    tv = {"id": uuid.uuid4().hex[:8], "name": name or f"TV {len(data['tvs']) + 1}", "auth": auth}
                    data["tvs"].append(tv)
                    data["active"] = tv["id"]
                write_tvs(data)
    except Exception as e:  # noqa: BLE001
        log.warning("Pairing failed: %s", e)
        return web.json_response({"ok": False, "error": "Could not reach YouTube - check the Mac's internet"}, status=502)
    if not ok:
        return web.json_response({"ok": False, "error": "That code did not work - get a fresh one from the TV."})
    log.info("Linked to a TV - reconnecting")
    await switch_reset()
    return web.json_response({"ok": True})


async def switch_reset():
    await stop_queue()
    for k in ("video_id", "state"):
        state[k] = None
    await restart_lounge()


async def tvs_list(request):
    data = load_tvs()
    return web.json_response({"active": data["active"],
                              "tvs": [{"id": t["id"], "name": t["name"]} for t in data["tvs"]]})


async def tvs_select(request):
    body = await request.json()
    data = load_tvs()
    tv = find_tv(data, str(body.get("id", "")))
    if not tv:
        return web.json_response({"ok": False, "error": "Unknown TV"}, status=404)
    if data["active"] != tv["id"]:
        data["active"] = tv["id"]
        write_tvs(data)
        log.info("Switching to TV: %s", tv["name"])
        await switch_reset()
    return web.json_response({"ok": True})


async def tvs_rename(request):
    body = await request.json()
    name = " ".join(str(body.get("name", "")).split())[:40]
    data = load_tvs()
    tv = find_tv(data, str(body.get("id", "")))
    if not tv or not name:
        return web.json_response({"ok": False, "error": "Unknown TV or empty name"}, status=400)
    tv["name"] = name
    write_tvs(data)
    if data["active"] == tv["id"]:
        APP["tv_name"] = name
    return web.json_response({"ok": True})


async def tvs_remove(request):
    body = await request.json()
    data = load_tvs()
    tv = find_tv(data, str(body.get("id", "")))
    if not tv:
        return web.json_response({"ok": False, "error": "Unknown TV"}, status=404)
    data["tvs"].remove(tv)
    was_active = data["active"] == tv["id"]
    if was_active:
        data["active"] = data["tvs"][0]["id"] if data["tvs"] else None
    write_tvs(data)
    log.info("Removed TV: %s", tv["name"])
    if was_active:
        await switch_reset()
    return web.json_response({"ok": True})


async def restart_lounge():
    """Drop the current TV link and start again from tv_link.json."""
    task = APP.get("lounge_task")
    if task:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    APP.pop("api", None)
    state["connected"] = False
    paired_event.clear()
    APP["lounge_task"] = asyncio.create_task(lounge_loop(None))


async def play(request):
    """Play one video. If it was picked from a playlist, send the playlist too:
       {video_id, playlist: {id, title, ids: [...]}}"""
    api = api_or_503(request)
    body = await request.json()
    vid = str(body.get("video_id", ""))
    if not VIDEO_ID.match(vid):
        return web.json_response({"ok": False, "error": "bad video id"}, status=400)

    pl = body.get("playlist")
    if pl:
        ids = [i for i in pl.get("ids", []) if isinstance(i, str) and VIDEO_ID.match(i)][:500]
        if vid in ids:
            await start_queue(str(pl.get("id", ""))[:60], str(pl.get("title", ""))[:200], ids, ids.index(vid))
        else:
            await stop_queue()
    else:
        await stop_queue()

    await ensure_connected(api)
    ok = await api.play_video(vid)
    if ok:
        state["video_id"] = vid
        state["current_time"] = 0.0
    return web.json_response({"ok": bool(ok)})


async def restart(request):
    api = api_or_503(request)
    await ensure_connected(api)
    ok = await api.seek_to(0)
    return web.json_response({"ok": bool(ok)})


async def command(request):
    api = api_or_503(request)
    body = await request.json()
    action = body.get("action")
    await ensure_connected(api)
    if action in ("next", "previous") and queue:
        ok = await advance_queue(reason=action, step=1 if action == "next" else -1)
    elif action == "stop_playlist":
        await stop_queue()
        ok = True
    elif action == "back10":
        ok = await api.seek_to(max(0.0, state["current_time"] - 10))
    elif action == "fwd10":
        ok = await api.seek_to(state["current_time"] + 10)
    elif action in ("play", "pause", "next", "previous"):
        ok = await getattr(api, action)()
    else:
        return web.json_response({"ok": False, "error": "unknown action"}, status=400)
    return web.json_response({"ok": bool(ok)})


async def suggestions(request):
    vid = request.query.get("video_id") or state["video_id"]
    if not vid:
        return web.json_response({"items": [], "has_more": False, "current": None})
    path = "/more" if request.query.get("more") else "/next"
    return await feed_get(request, path, {"v": vid})


async def playlist(request):
    list_id = request.query.get("list_id", "")
    params = {"list": list_id}
    if request.query.get("first_video"):
        params["v"] = request.query["first_video"]
    return await feed_get(request, "/playlist", params)


# ---------- app setup ----------

async def on_startup(app):
    global paired_event, _advancing
    paired_event = asyncio.Event()
    _advancing = asyncio.Lock()
    app["http"] = ClientSession(timeout=ClientTimeout(total=25))
    APP["lounge_task"] = asyncio.create_task(lounge_loop(app))


async def on_cleanup(app):
    APP["lounge_task"].cancel()
    try:
        await APP["lounge_task"]
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass
    await app["http"].close()


@web.middleware
async def no_stale_pages(request, handler):
    """Make the iPad (especially the Home Screen app) always fetch fresh pages and data."""
    resp = await handler(request)
    p = request.path
    if p in ("/", "/setup", "/manifest.json") or p.endswith(".html") or p.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    elif p.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"      # revalidate (cheap 304 if unchanged)
    return resp


def file_version(path):
    try:
        return int(path.stat().st_mtime)
    except OSError:
        return 0


def make_app():
    app = web.Application(client_max_size=13 * 1024 * 1024, middlewares=[no_stale_pages])
    app.router.add_get("/", index)
    app.router.add_get("/manifest.json", manifest)
    app.router.add_get("/setup", setup_page)
    app.router.add_get("/api/account", account)
    app.router.add_get("/api/settings", get_settings)
    app.router.add_post("/api/appearance", set_appearance)
    app.router.add_post("/api/background", upload_background)
    app.router.add_get("/background", background)
    app.router.add_post("/api/shortcuts", set_shortcuts)
    app.router.add_post("/api/recent/clear", clear_recent)
    app.router.add_get("/api/search", search)
    app.router.add_get("/api/suggest", suggest)
    app.router.add_get("/api/home", home)
    app.router.add_post("/api/cookie", set_cookie)
    app.router.add_get("/api/status", status)
    app.router.add_post("/api/pair", pair)
    app.router.add_get("/api/tvs", tvs_list)
    app.router.add_post("/api/tvs/select", tvs_select)
    app.router.add_post("/api/tvs/remove", tvs_remove)
    app.router.add_post("/api/tvs/rename", tvs_rename)
    app.router.add_post("/api/play", play)
    app.router.add_post("/api/restart", restart)
    app.router.add_post("/api/cmd", command)
    app.router.add_get("/api/suggestions", suggestions)
    app.router.add_get("/api/playlist", playlist)
    app.router.add_static("/static", STATIC)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def tls_context():
    """Self-signed certificate for the setup page, made once with openssl."""
    if not (CERT_FILE.exists() and KEY_FILE.exists()):
        try:
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                 "-subj", f"/CN={socket.gethostname()}", "-keyout", str(KEY_FILE), "-out", str(CERT_FILE)],
                check=True, capture_output=True)
            os.chmod(KEY_FILE, 0o600)
            log.info("Created a self-signed certificate for the setup page")
        except Exception as e:  # noqa: BLE001
            log.warning("No HTTPS (could not create certificate: %s)", e)
            return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT_FILE, KEY_FILE)
    return ctx


async def main():
    runner = web.AppRunner(make_app())
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    log.info("Remote:      http://<this-computer>:%d", PORT)
    ctx = tls_context()
    if ctx:
        await web.TCPSite(runner, "0.0.0.0", TLS_PORT, ssl_context=ctx).start()
        log.info("Setup page:  https://<this-computer>:%d/setup", TLS_PORT)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
