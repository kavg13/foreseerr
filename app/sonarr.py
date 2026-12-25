"""Sonarr access: what it already has, TVDB lookups, and list syncing."""
import logging
import re
import urllib.parse

from . import config, net

log = logging.getLogger("sonarr")


def _api(method, path, data=None):
    return net.request(method, config.SONARR_URL + "/api/v3" + path, data=data,
                       headers={"X-Api-Key": config.SONARR_API_KEY})


def norm(s):
    s = (s or "").lower()
    s = s.replace("&", "and")
    s = re.sub(r"\(\d{4}\)", "", s)          # "Hirayasumi (2027)" -> "hirayasumi"
    return re.sub(r"[^a-z0-9]", "", s)


def key(t):
    """Normalized title usable for matching, or "" if it's too short or mostly non-Latin
    (stripping a Japanese nickname like "キミ戦 3" would leave just "3")."""
    t = t or ""
    n = norm(t)
    latin = sum(c.isascii() and c.isalpha() for c in t)
    other = sum(not c.isascii() for c in t)
    if len(n) < 4 or not re.search(r"[a-z]", n) or other > latin:
        return ""
    return n


class Library:
    """Snapshot of Sonarr's series: tvdb ids and a title index."""

    def __init__(self, series):
        self.tvdb = {s["tvdbId"]: s for s in series if s.get("tvdbId")}
        self.titles = {}
        for s in series:
            for t in [s["title"]] + [a["title"] for a in s.get("alternateTitles") or []]:
                n = key(t)
                if n:
                    self.titles.setdefault(n, s)

    def by_title(self, *titles):
        for t in titles:
            n = key(t)
            s = self.titles.get(n) if n else None
            if s:
                return s
        return None


def library():
    return Library(_api("GET", "/series"))


def lookup(term):
    return _api("GET", "/series/lookup?term=" + urllib.parse.quote(term)) or []


def find_tvdb(titles, year=None):
    """Exact (normalized) title match in Sonarr's TVDB search. Returns (tvdb_id, title) or None.
    Only exact matches count, so a similar-looking show is never picked by mistake."""
    usable = [t for t in titles if key(t)]
    wanted = {key(t) for t in usable}
    for term in usable[:4]:
        try:
            results = lookup(term)
        except Exception as e:
            log.info("lookup failed for %r: %s", term, e)
            continue
        for r in results[:10]:
            names = [r.get("title", "")] + [a["title"] for a in r.get("alternateTitles") or []]
            if not wanted & {key(n) for n in names}:
                continue
            ry = r.get("year") or 0
            if year and ry and abs(ry - year) > 1:
                continue  # same name, different show (e.g. an older series)
            if not year and ry and r.get("status") != "upcoming":
                continue  # premiere date unknown: only accept a show TheTVDB lists as upcoming
            return r["tvdbId"], r["title"]
    return None


OUR_PREFIXES = ("Foreseerr:", "Announce Watch:")


def tvdb_exists(tvdb_id):
    """False only when Sonarr's metadata server says the TheTVDB id doesn't exist
    (the community anime map sometimes holds ids TheTVDB has since removed)."""
    try:
        return bool(lookup(f"tvdb:{tvdb_id}"))
    except Exception as e:
        log.info("tvdb check for %s failed: %s", tvdb_id, e)
        return True


def sync_lists():
    """Ask Sonarr to read our import lists now. A plain ImportListSync skips lists read in the
    last 6 hours (their minimum refresh interval), so each list is synced by its id, which
    forces a fresh read."""
    if config.DRY_RUN:
        log.info("[dry run] would trigger ImportListSync")
        return
    from . import db
    for l in _api("GET", "/importlist") or []:
        if any(l["name"].startswith(p) for p in OUR_PREFIXES):
            _api("POST", "/command", {"name": "ImportListSync", "definitionId": l["id"]})
    # check back soon so the shows move to "added" without waiting for the 3-hour match
    import time
    db.kv_set("synced_at", time.time())
    db.kv_set("match_soon", time.time() + 600)


def _list_url(kind):
    url = f"{config.PUBLIC_URL}/sonarr/{kind}.json"
    return url + (f"?k={config.LIST_KEY}" if config.LIST_KEY else "")


def _anime_tags():
    """Id of the SONARR_ANIME_TAG tag, creating it if Sonarr doesn't have it."""
    label = config.SONARR_ANIME_TAG.strip().lower()
    if not label:
        return []
    tag = next((t for t in _api("GET", "/tag") or [] if t["label"].lower() == label), None)
    if not tag and not config.DRY_RUN:
        tag = _api("POST", "/tag", {"label": label})
    return [tag["id"]] if tag else []


def ensure_import_lists():
    """Create (or rename/repoint) the two Custom List import lists in Sonarr."""
    existing = _api("GET", "/importlist") or []
    first = None
    if not (config.SONARR_ANIME_ROOT and config.SONARR_TV_ROOT):
        roots = _api("GET", "/rootfolder") or []
        if not roots:
            raise RuntimeError("Sonarr has no root folders; add one or set SONARR_TV_ROOT")
        first = roots[0]["path"]
    specs = [
        ("anime", config.SONARR_ANIME_ROOT or first, "anime", _anime_tags()),
        ("tv", config.SONARR_TV_ROOT or first, "standard", []),
    ]
    schema = next(s for s in _api("GET", "/importlist/schema") if s["implementation"] == "CustomImport")
    for kind, root, stype, tags in specs:
        name = f"{config.APP_NAME}: {'anime' if kind == 'anime' else 'TV'}"
        url = _list_url(kind)
        cur = next((l for l in existing if any(l["name"].startswith(p) for p in OUR_PREFIXES)
                    and l["seriesType"] == stype), None)
        if cur:
            base = next((f.get("value") for f in cur["fields"] if f["name"] == "baseUrl"), None)
            if cur["name"] == name and base == url:
                continue
            cur["name"] = name
            cur["fields"] = [dict(f, value=url) if f["name"] == "baseUrl" else f for f in cur["fields"]]
            if not config.DRY_RUN:
                _api("PUT", f"/importlist/{cur['id']}", cur)
                log.info("Updated Sonarr import list %s", name)
            continue
        body = dict(schema)
        for k in ("infoLink", "message", "presets"):
            body.pop(k, None)
        body.update(
            name=name, enableAutomaticAdd=True, searchForMissingEpisodes=True,
            shouldMonitor="all", monitorNewItems="all", rootFolderPath=root,
            qualityProfileId=config.SONARR_PROFILE, seriesType=stype, seasonFolder=True, tags=tags,
        )
        body["fields"] = [dict(f, value=url) if f["name"] == "baseUrl" else f for f in body["fields"]]
        if config.DRY_RUN:
            log.info("[dry run] would create import list %s", name)
            continue
        _api("POST", "/importlist", body)
        log.info("Created Sonarr import list %s", name)
