"""Taste matching: how well an announced show fits what a person actually watches on Plex.

Each person's profile comes from their own Tautulli history: which shows they played and
how much, plus each show's genres, studio/network and TheTVDB id (from Tautulli's metadata,
cached). Anime is scored against their anime plays, TV against their TV plays and movies
against their movie plays (anime movies against anime).

score = 75% genre fit + 25% studio/network fit, and at least 97% if they watched an earlier
season (same TheTVDB series, or the AniList prequel). Used only by the "For you" tab."""
import json
import logging
import threading
import time
import urllib.parse

from . import config, db, net

log = logging.getLogger("taste")

PROFILE_TTL = 6 * 3600
# Libraries left out of taste (kids' viewing on a parent's account would swamp it)
EXCLUDE_LIBS = [x.strip().lower() for x in config._get("TASTE_EXCLUDE_LIBRARIES", "kid").split(",")]
META_TTL = 30 * 86400
_profiles = {}   # plex_id -> {"at", "anime": {...}, "tv": {...}}
_building = set()
_lock = threading.Lock()

IGNORE = {"animation", "anime", "", "tv movie"}
SPLIT = {
    "action & adventure": ["action", "adventure"], "sci-fi & fantasy": ["sci-fi", "fantasy"],
    "science fiction": ["sci-fi"], "science-fiction": ["sci-fi"], "war & politics": ["war"],
    "mahou shoujo": ["magical girl"], "suspense": ["thriller"], "children": ["kids"],
    "family": ["family"], "boys love": ["romance"], "girls love": ["romance"],
    "award winning": [], "gourmet": ["slice of life"], "avant garde": [],
}


def canon(genres):
    out = set()
    for g in genres or []:
        g = g.strip().lower()
        if g in IGNORE:
            continue
        out.update(SPLIT.get(g, [g]))
    return out


def _studios(text):
    return {s.strip().lower() for s in (text or "").split(",") if s.strip()}


def _tautulli(cmd, **params):
    q = urllib.parse.urlencode({"apikey": config.TAUTULLI_API_KEY, "cmd": cmd, **params})
    return net.get(f"{config.TAUTULLI_URL}/api/v2?{q}", timeout=60)["response"]["data"]


def _ensure_table():
    db.conn().execute("""CREATE TABLE IF NOT EXISTS show_meta (
        rating_key TEXT PRIMARY KEY, title TEXT, library TEXT, genres TEXT, studio TEXT,
        tvdb INTEGER, fetched REAL)""")


def _meta(rating_key):
    _ensure_table()
    r = db.conn().execute("SELECT * FROM show_meta WHERE rating_key=?", (str(rating_key),)).fetchone()
    if r and time.time() - r["fetched"] < META_TTL:
        return dict(r)
    try:
        d = _tautulli("get_metadata", rating_key=rating_key)
    except Exception as e:
        log.debug("metadata %s failed: %s", rating_key, e)  # usually a show since deleted from Plex
        return dict(r) if r else None
    if not d:
        return None
    tvdb = next((int(g.split("://")[1]) for g in d.get("guids") or [] if g.startswith("tvdb://")
                 and g.split("://")[1].isdigit()), None)
    row = (str(rating_key), d.get("title"), d.get("library_name") or "", json.dumps(d.get("genres") or []),
           d.get("studio") or "", tvdb, time.time())
    with db._lock:
        db.conn().execute("INSERT OR REPLACE INTO show_meta VALUES (?,?,?,?,?,?,?)", row)
        db.conn().commit()
    return {"rating_key": row[0], "title": row[1], "library": row[2], "genres": row[3],
            "studio": row[4], "tvdb": row[5], "fetched": row[6]}


def _plays(plex_id, media_type, key_field):
    plays, start = {}, 0
    while True:
        d = _tautulli("get_history", user_id=plex_id, media_type=media_type, length=1000, start=start)
        rows = d.get("data") or []
        for r in rows:
            k = r.get(key_field)
            if k:
                plays[k] = plays.get(k, 0) + (r.get("group_count") or 1)
        start += len(rows)
        if not rows or start >= (d.get("recordsFiltered") or 0) or start >= 20000:
            break
    return plays


def build(plex_id):
    """Read the person's play history and turn it into genre/studio weights per kind."""
    plays = {k: (n, False) for k, n in _plays(plex_id, "episode", "grandparent_rating_key").items()}
    try:
        # a movie play counts like ~3 episodes (similar watch time)
        plays.update({k: (n * 3, True) for k, n in _plays(plex_id, "movie", "rating_key").items()})
    except Exception as e:
        log.info("movie history for %s failed: %s", plex_id, e)
    prof = {"at": time.time()}
    for kind in ("anime", "tv", "movie"):
        prof[kind] = {"genres": {}, "studios": {}, "tvdb": {}, "total": 0}
    for k, (n, is_movie) in plays.items():
        m = _meta(k)
        if not m:
            continue
        lib = (m["library"] or "").lower()
        if any(x and x in lib for x in EXCLUDE_LIBS):
            continue
        kind = "anime" if "anime" in lib else ("movie" if is_movie else "tv")
        p = prof[kind]
        p["total"] += n
        for g in canon(json.loads(m["genres"] or "[]")):
            p["genres"][g] = p["genres"].get(g, 0) + n
        for s in _studios(m["studio"]):
            p["studios"][s] = p["studios"].get(s, 0) + n
        if m["tvdb"]:
            p["tvdb"][m["tvdb"]] = m["title"]
    log.info("Taste profile for %s: %d titles, %d anime, %d TV, %d movie plays", plex_id, len(plays),
             prof["anime"]["total"], prof["tv"]["total"], prof["movie"]["total"])
    return prof


def profile_for(plex_id):
    """The cached profile, or None while it's being built (starts a build if needed)."""
    if not plex_id or not config.TAUTULLI_API_KEY:
        return None
    p = _profiles.get(plex_id)
    if p and time.time() - p["at"] < PROFILE_TTL:
        return p
    with _lock:
        if plex_id not in _building:
            _building.add(plex_id)
            threading.Thread(target=_build_bg, args=(plex_id,), daemon=True).start()
    return p  # stale profile is fine while a fresh one builds


def _build_bg(plex_id):
    try:
        _profiles[plex_id] = build(plex_id)
    except Exception:
        log.exception("Taste profile for %s failed", plex_id)
    finally:
        _building.discard(plex_id)


def status_for(plex_id):
    if not config.TAUTULLI_API_KEY:
        return "off"
    if plex_id in _profiles:
        p = _profiles[plex_id]
        return "ready" if any(p[k]["total"] for k in ("anime", "tv", "movie")) else "empty"
    return "building"


def score(item, prof):
    """{"score": 0-100, "why": "..."} or None if the person has no plays of this kind."""
    kind = "anime" if item["kind"] == "movie" and item["info"].get("anime") else item["kind"]
    p = prof.get(kind) if prof else None
    if (not p or not p["total"]) and kind == "anime" and item["kind"] == "movie":
        p = prof.get("movie")
    if not p or not p["total"]:
        return None
    from . import watch
    # watched an earlier season?
    tvdb_ids = {item.get("tvdb_id")}
    for rel in item["info"].get("relations") or []:
        if rel["type"] in ("PREQUEL", "PARENT"):
            t = watch._map.get(rel["anilist_id"])
            if t:
                tvdb_ids.add(int(t))
    seen = next((p["tvdb"][t] for t in tvdb_ids if t and t in p["tvdb"]), None)

    gw = p["genres"]
    genres = canon(item["info"].get("genres"))
    genre_fit = 0.0
    if genres and gw:
        top = max(gw.values())
        norm = {g: w / top for g, w in gw.items()}
        # precision: are the show's genres ones you watch?  coverage: does it hit your top three?
        precision = sum(norm.get(g, 0) for g in genres) / len(genres)
        top3 = sorted(norm.values(), reverse=True)[:3]
        coverage = min(1.0, sum(norm.get(g, 0) for g in genres) / (sum(top3) or 1))
        genre_fit = (precision * coverage) ** 0.5
    sw = p["studios"]
    studios = _studios(item["info"].get("studio"))
    studio_fit = max((sw.get(s, 0) for s in studios), default=0) / (max(sw.values()) if sw else 1)
    fit = 0.75 * genre_fit + 0.25 * studio_fit if studios else genre_fit
    if seen:
        fit = max(fit, 0.97)

    why = []
    if seen:
        why.append(f"you watched {seen}")
    top = sorted((g for g in genres if gw.get(g)), key=lambda g: -gw[g])[:3]
    if top:
        why.append("you watch a lot of " + ", ".join(g.title() for g in top))
    hit = next((s for s in studios if sw.get(s)), None)
    if hit:
        why.append(f"{hit.title()} shows are in your history")
    return {"score": round(100 * min(fit, 1.0)), "why": "; ".join(why)}
