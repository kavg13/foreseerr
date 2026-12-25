"""Web server: sign-in with Plex, the page (ui.html), its JSON API, and the lists Sonarr and
Radarr read.

Everything except /health, the sign-in routes and the page shell needs a session.
The Sonarr/Radarr lists need ?k=<LIST_KEY>, because the site is reachable from the internet."""
import hmac
import http.cookies
import json
import logging
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import auth, config, db, labels, net, radarr, seerr, taste, titles, userreq, watch

log = logging.getLogger("web")

_UI = os.path.join(os.path.dirname(__file__), "ui.html")
_STATIC = os.path.join(os.path.dirname(__file__), "static")
_TYPES = {".png": "image/png", ".webp": "image/webp", ".json": "application/manifest+json"}
MANIFEST = json.dumps({
    "name": config.APP_NAME, "short_name": config.APP_NAME, "start_url": "/", "display": "standalone",
    "background_color": "#050817", "theme_color": "#050817",
    "icons": [{"src": f"/static/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)],
})
_running = threading.Event()
HIDDEN_FOR_USERS = ("covered", "expired", "cancelled")


_EN = {"at": 0, "map": {}}


def _en_map():
    if time.time() - _EN["at"] > 60:
        _EN.update(at=time.time(), map=titles.all_cached())
    return _EN["map"]


def display_title(it):
    return _en_map().get(it["key"]) or it["title"]


def aka(it):
    shown = display_title(it)
    names = [it["title"], *it["alt_titles"]]
    out = []
    for n in names:
        if n and n != shown and n not in out:
            out.append(n)
    return out[:8]


def _public(it, me=None, reqs=None, queue_pos=None, match=None):
    info = it["info"]
    d = {
        "key": it["key"], "kind": it["kind"], "title": display_title(it),
        "aka": aka(it),
        "alts": [a for a in it["alt_titles"] if a.isascii()][:2],
        "start": it.get("start_date"), "studio": info.get("studio") or "",
        "genres": (info.get("genres") or [])[:4], "pop": it["popularity"] or 0,
        "labels": [dict(l, d=labels.describe(l["t"])) for l in info.get("labels") or []],
        "tvdb": it.get("tvdb_id"), "tmdb": it.get("tmdb_id") if it["kind"] == "movie" else None,
        "anime": it["kind"] == "anime" or bool(info.get("anime")), "status": it["status"],
        "url": _web_url(info.get("url")), "image": _web_url(info.get("image")), "overview": info.get("overview") or "",
        "format": info.get("format") or "", "updated": it.get("updated"),
    }
    if queue_pos is not None:
        d["queue"] = queue_pos  # 0 = on the list Sonarr/Radarr reads now; n = shows ahead of it
    if match:
        d["match"] = match
    reqs = reqs or []
    if me and me["is_admin"]:
        d["reason"] = it.get("reason") or ""
        d["requests"] = [{"name": r["user_name"], "status": r["status"], "message": r["message"]}
                         for r in reqs if r["status"] != "cancelled"]
    mine = next((r for r in reqs if me and r["seerr_id"] == me["seerr_id"] and r["status"] != "cancelled"), None)
    d["mine"] = {"status": mine["status"], "message": mine["message"], "at": mine["created"]} if mine else None
    return d


def _web_url(u):
    """Only http(s) links from the source data reach the page (no javascript: etc.)."""
    return u if isinstance(u, str) and u.lower().startswith(("https://", "http://")) else None


def _list_key_ok(qs):
    """The Sonarr/Radarr lists need ?k=LIST_KEY. No LIST_KEY set = lists are off."""
    k = qs.get("k", [""])[0]
    return bool(config.LIST_KEY) and hmac.compare_digest(k.encode(), config.LIST_KEY.encode())


def api_items(me):
    by_item = {}
    for r in db.requests_where():
        by_item.setdefault(r["item_key"], []).append(r)
    items = db.by_status()
    if not me["is_admin"]:
        items = [it for it in items if it["status"] not in HIDDEN_FOR_USERS]
    qpos = {}
    for kind in ("anime", "tv", *(f"movie:{l}" for l in radarr.LISTS)):
        for i, it in enumerate(_queue(kind)):
            qpos[it["key"]] = max(0, i - config.DRIP_BATCH + 1)
    prof = taste.profile_for(me.get("plex_id"))
    return {
        "items": [_public(it, me, by_item.get(it["key"]), qpos.get(it["key"]),
                          taste.score(it, prof) if prof else None) for it in items],
        "taste": taste.status_for(me.get("plex_id")),
        "taste_min": config.TASTE_MIN_MATCH,
        "scraped_at": float(db.kv_get("scraped_at", 0)) or None,
        "matched_at": float(db.kv_get("matched_at", 0)) or None,
        "running": _running.is_set(),
        "dry_run": config.DRY_RUN,
    }


def _queue(kind):
    """Listed items for one list, in the order they went on it (drip-feed order).
    kind is 'anime', 'tv' or 'movie:<radarr list>'."""
    rows = db.by_status("listed", order="COALESCE(listed_at, updated)")
    if kind.startswith("movie:"):
        return [it for it in rows if it["kind"] == "movie" and it.get("tmdb_id")
                and radarr.list_for(it) == kind[6:]]
    return [it for it in rows if it["kind"] == kind and it.get("tvdb_id")]


def sonarr_list(kind):
    """Only the next DRIP_BATCH shows, so a big batch reaches Sonarr gradually."""
    return [{"tvdbId": it["tvdb_id"], "title": it["title"]} for it in _queue(kind)[:config.DRIP_BATCH]]


def radarr_list(name):
    """Radarr Custom List format: [{"id": tmdb movie id, "title": ...}]."""
    return [{"id": it["tmdb_id"], "title": it["title"]} for it in _queue(f"movie:{name}")[:config.DRIP_BATCH]]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    # ------------------------------------------------------------ helpers
    def _send(self, code, body=b"", ctype="text/html; charset=utf-8", headers=()):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200, headers=()):
        self._send(code, json.dumps(obj), "application/json", headers)

    def _redirect(self, url, headers=()):
        self._send(302, b"", "text/plain", [("Location", url), *headers])

    def _cookies(self):
        c = http.cookies.SimpleCookie()
        try:
            c.load(self.headers.get("Cookie") or "")
        except http.cookies.CookieError:
            pass
        return {k: v.value for k, v in c.items()}

    def _https(self):
        return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    def _base(self):
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").strip()
        if host not in config.ALLOWED_HOSTS:
            return config.SITE_URL
        return f"{'https' if self._https() else 'http'}://{host}"

    def _cookie(self, name, value, max_age):
        parts = [f"{name}={value}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
        if self._https():
            parts.append("Secure")
        return ("Set-Cookie", "; ".join(parts))

    def _me(self):
        s = auth.session(self._cookies().get(auth.COOKIE))
        if not s:
            return None
        u = seerr.by_id(s["seerr_id"])  # re-check: removed users lose access, admin rights stay current
        if not u:
            return None
        s["is_admin"] = seerr.is_admin(u)
        s["plex_id"] = u.get("plexId")
        return s

    # ------------------------------------------------------------ GET
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        path, qs = url.path, urllib.parse.parse_qs(url.query)
        try:
            if path == "/":
                with open(_UI, "rb") as f:
                    return self._send(200, f.read())
            if path.startswith("/static/"):
                return self._static(path[8:])
            if path == "/manifest.json":
                return self._send(200, MANIFEST, "application/manifest+json")
            if path == "/health":
                return self._json({"ok": True, "counts": db.counts()})
            if path in ("/sonarr/anime.json", "/sonarr/tv.json"):
                if not _list_key_ok(qs):
                    return self._send(403, "forbidden", "text/plain")
                return self._json(sonarr_list(path.split("/")[-1][:-5]))
            if path in tuple(f"/radarr/{l}.json" for l in radarr.LISTS):
                if not _list_key_ok(qs):
                    return self._send(403, "forbidden", "text/plain")
                return self._json(radarr_list(path.split("/")[-1][:-5]))
            if path == "/auth/login":
                pin_id, plex_url = auth.start(self._base())
                return self._redirect(plex_url, [self._cookie(auth.PIN_COOKIE, pin_id, 900)])
            if path == "/auth/callback":
                return self._callback()

            me = self._me()
            if path == "/api/me":
                if not me:
                    return self._json({"signed_in": False, "app": config.APP_NAME, "bot": config.BOT_NAME}, 401)
                return self._json({"signed_in": True, "app": config.APP_NAME, "bot": config.BOT_NAME, "name": me["name"],
                                   "avatar": me["avatar"], "admin": me["is_admin"]})
            if path == "/api/items":
                if not me:
                    return self._json({"error": "sign in"}, 401)
                return self._json(api_items(me))
            return self._send(404, "not found", "text/plain")
        except Exception:
            log.exception("GET %s failed", path)
            return self._send(500, "error", "text/plain")

    def _static(self, name):
        """Public images (icon, banner): plain file names from app/static only."""
        ext = os.path.splitext(name)[1]
        if "/" in name or "\\" in name or name.startswith(".") or ext not in _TYPES:
            return self._send(404, "not found", "text/plain")
        f = os.path.join(_STATIC, name)
        if not os.path.isfile(f):
            return self._send(404, "not found", "text/plain")
        with open(f, "rb") as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", _TYPES[ext])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _callback(self):
        pin_id = self._cookies().get(auth.PIN_COOKIE)
        clear_pin = self._cookie(auth.PIN_COOKIE, "", 0)
        if not pin_id:
            return self._redirect("/?denied=" + urllib.parse.quote("Sign-in expired. Please try again."), [clear_pin])
        last = None
        for _ in range(3):  # Plex can take a moment to attach the token to the PIN
            try:
                u, plex_user = auth.finish(pin_id)
                token = auth.new_session(u, plex_user)
                return self._redirect("/", [clear_pin, self._cookie(auth.COOKIE, token, config.SESSION_DAYS * 86400)])
            except PermissionError as e:
                last = str(e)
                if "wasn't completed" not in last:
                    break
                time.sleep(1.5)
            except net.HTTPError as e:
                last = f"Plex sign-in failed ({e.status}). Please try again."
                break
        return self._redirect("/?denied=" + urllib.parse.quote(last or "Sign-in failed."), [clear_pin])

    # ------------------------------------------------------------ POST
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        # CSRF: only JSON bodies (cross-site forms can't send them) from our own origin
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc not in config.ALLOWED_HOSTS:
            return self._send(403, "bad origin", "text/plain")
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._send(415, "json only", "text/plain")
        try:
            n = max(0, min(int(self.headers.get("Content-Length") or 0), 10000))
        except ValueError:
            return self._send(400, "bad length", "text/plain")
        try:
            form = json.loads(self.rfile.read(n).decode() or "{}")
        except ValueError:
            return self._send(400, "bad json", "text/plain")

        if path == "/auth/logout":
            auth.end(self._cookies().get(auth.COOKIE))
            return self._json({"ok": True}, headers=[self._cookie(auth.COOKIE, "", 0)])
        if path != "/action":
            return self._send(404, "not found", "text/plain")
        me = self._me()
        if not me:
            return self._json({"error": "sign in"}, 401)
        op, key = str(form.get("op", "")), str(form.get("key", ""))
        err = None
        if op == "request" and key:
            _, err = userreq.request(key, me["seerr_id"], me["name"])
        elif op == "cancel" and key:
            userreq.cancel(key, me["seerr_id"])
        elif me["is_admin"]:
            if op == "approve" and key:
                watch.approve(key)
            elif op == "skip" and key:
                watch.skip(key)
            elif op == "undo" and key:
                watch.undo(key)
            elif op == "run" and not _running.is_set():
                threading.Thread(target=_run_now, daemon=True).start()
        else:
            return self._json({"error": "admins only"}, 403)
        item = db.get(key) if key else None
        reqs = db.requests_where(item_key=key) if key else []
        return self._json({"ok": not err, "error": err, "running": _running.is_set(),
                           "item": _public(item, me, reqs) if item else None})


def _run_now():
    _running.set()
    try:
        watch.scrape()
        watch.match()
    except Exception:
        log.exception("manual run failed")
    finally:
        _running.clear()


def serve():
    srv = ThreadingHTTPServer(("0.0.0.0", config.WEB_PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log.info("Web page on port %d", config.WEB_PORT)
    return srv
