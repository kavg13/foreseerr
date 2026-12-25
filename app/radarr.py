"""Radarr access: what it already has, TMDB movie lookups, and list syncing.
The movie version of sonarr.py: Radarr reads our "Custom Lists" (RadarrListImport),
which are JSON arrays of {"id": <tmdb movie id>}."""
import logging
import time
import urllib.parse

from . import config, net
from .sonarr import OUR_PREFIXES, key

log = logging.getLogger("radarr")

LISTS = ("movies", "kids")  # /radarr/movies.json and /radarr/kids.json


def enabled():
    return bool(config.MOVIES and config.RADARR_API_KEY)


def _api(method, path, data=None):
    return net.request(method, config.RADARR_URL + "/api/v3" + path, data=data,
                       headers={"X-Api-Key": config.RADARR_API_KEY})


class Library:
    """Snapshot of Radarr's movies: tmdb ids, collections and a (title, year) index."""

    def __init__(self, movies):
        self.tmdb = {m["tmdbId"]: m for m in movies if m.get("tmdbId")}
        self.collections = {}
        for m in movies:
            c = (m.get("collection") or {}).get("tmdbId")
            if c:
                self.collections.setdefault(c, m)
        self.titles = {}
        for m in movies:
            for t in [m["title"], m.get("originalTitle")] + [a["title"] for a in m.get("alternateTitles") or []]:
                n = key(t)
                if n:
                    self.titles.setdefault((n, m.get("year") or 0), m)

    def by_title(self, titles, year):
        """Same title and release year (within a year): remakes share titles, so the year counts."""
        if not year:
            return None
        for t in titles:
            n = key(t)
            for y in (year, year - 1, year + 1):
                m = self.titles.get((n, y)) if n else None
                if m:
                    return m
        return None


class _Empty(Library):
    def __init__(self):
        super().__init__([])


def library():
    if not enabled():
        return _Empty()
    return Library(_api("GET", "/movie"))


def lookup(term):
    return _api("GET", "/movie/lookup?term=" + urllib.parse.quote(term)) or []


def find_tmdb(titles, year=None):
    """Exact (normalized) title match in Radarr's TMDB search, for anime movies with no TMDB id
    in the anime map. Returns (tmdb_id, title) or None."""
    usable = [t for t in titles if key(t)]
    wanted = {key(t) for t in usable}
    for term in usable[:4]:
        try:
            results = lookup(term)
        except Exception as e:
            log.info("lookup failed for %r: %s", term, e)
            continue
        for r in results[:10]:
            names = [r.get("title", ""), r.get("originalTitle", "")] + \
                    [a["title"] for a in r.get("alternateTitles") or []]
            if not wanted & {key(n) for n in names if n}:
                continue
            ry = r.get("year") or 0
            if year and ry and abs(ry - year) > 1:
                continue
            if not year and r.get("status") not in ("announced", "tba"):
                continue  # release date unknown: only accept a movie TMDB lists as upcoming
            return r["tmdbId"], r["title"]
    return None


def list_for(item):
    """Which Radarr list a movie goes on: kids (TMDB 'Family', not anime) or movies."""
    info = item["info"]
    if config.RADARR_KIDS_ROOT and not info.get("anime") and "Family" in (info.get("genres") or []):
        return "kids"
    return "movies"


def sync_lists():
    """Make Radarr read our lists now (by list id, which skips the minimum refresh interval)."""
    if not enabled():
        return
    if config.DRY_RUN:
        log.info("[dry run] would trigger Radarr ImportListSync")
        return
    from . import db
    for l in _api("GET", "/importlist") or []:
        if any(l["name"].startswith(p) for p in OUR_PREFIXES):
            _api("POST", "/command", {"name": "ImportListSync", "definitionId": l["id"]})
    db.kv_set("radarr_synced_at", time.time())
    db.kv_set("match_soon", time.time() + 600)


def first_root():
    roots = _api("GET", "/rootfolder") or []
    if not roots:
        raise RuntimeError("Radarr has no root folders; add one or set RADARR_ROOT")
    return roots[0]["path"]


def _list_url(kind):
    url = f"{config.PUBLIC_URL}/radarr/{kind}.json"
    return url + (f"?k={config.LIST_KEY}" if config.LIST_KEY else "")


def ensure_import_lists():
    """Create (or rename/repoint) the two Custom Lists in Radarr."""
    if not enabled():
        return
    existing = _api("GET", "/importlist") or []
    schema = next(s for s in _api("GET", "/importlist/schema") if s["implementation"] == "RadarrListImport")
    root = config.RADARR_ROOT or first_root()
    specs = [("movies", "movies", root)]
    if config.RADARR_KIDS_ROOT:
        specs.append(("kids", "kids movies", config.RADARR_KIDS_ROOT))
    for kind, label, root in specs:
        name = f"{config.APP_NAME}: {label}"
        url = _list_url(kind)
        cur = next((l for l in existing if any(l["name"].startswith(p) for p in OUR_PREFIXES)
                    and l.get("rootFolderPath") == root), None)
        if cur:
            base = next((f.get("value") for f in cur["fields"] if f["name"] == "url"), None)
            if cur["name"] == name and base == url:
                continue
            cur["name"] = name
            cur["fields"] = [dict(f, value=url) if f["name"] == "url" else f for f in cur["fields"]]
            if not config.DRY_RUN:
                _api("PUT", f"/importlist/{cur['id']}?forceSave=true", cur)
                log.info("Updated Radarr import list %s", name)
            continue
        body = dict(schema)
        for k in ("infoLink", "message", "presets"):
            body.pop(k, None)
        body.update(
            name=name, enabled=True, enableAuto=True, monitor="movieOnly", searchOnAdd=True,
            rootFolderPath=root, qualityProfileId=config.RADARR_PROFILE,
            minimumAvailability=config.RADARR_MIN_AVAILABILITY, tags=[],
        )
        body["fields"] = [dict(f, value=url) if f["name"] == "url" else f for f in body["fields"]]
        if config.DRY_RUN:
            log.info("[dry run] would create Radarr import list %s", name)
            continue
        _api("POST", "/importlist?forceSave=true", body)  # lists start empty
        log.info("Created Radarr import list %s", name)
