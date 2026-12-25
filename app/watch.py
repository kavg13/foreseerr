"""The work: scrape announcements, ask for approval, match to TheTVDB/TMDB, hand to Sonarr/Radarr."""
import datetime as dt
import json
import logging
import os
import time

from . import config, db, dm, net, radarr, sonarr, sources

log = logging.getLogger("watch")

SEQUEL_RELATIONS = {"PREQUEL", "PARENT"}
EXPIRE_DAYS = 120  # an approved show that aired this long ago with no TVDB match is dropped

# ---------------------------------------------------------------- AniList -> TVDB map

_map = {}
_tmdb = {}  # anilist id -> (tmdb tv id, tmdb season number or None)
_mal_map = {}  # MyAnimeList id -> tvdb id
_mal_tmdb = {}  # MyAnimeList id -> (tmdb tv id, season)
_tmdb_movie = {}  # anilist id -> tmdb movie id
_MAP_FILE = os.path.join(os.path.dirname(config.DB_PATH) or ".", "anime-map.json")


def refresh_mapping(force=False):
    """Community AniList->TVDB id map (Fribb/anime-lists), refreshed daily."""
    global _map
    last = float(db.kv_get("mapping_at", 0))
    if not force and _map and time.time() - last < config.MAPPING_EVERY_MIN * 60:
        return
    data = None
    try:
        data = net.get(config.FRIBB_URL, timeout=120)
        with open(_MAP_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)
        db.kv_set("mapping_at", time.time())
    except Exception as e:
        log.warning("Anime map download failed (%s); using cached copy", e)
        if os.path.exists(_MAP_FILE):
            with open(_MAP_FILE, encoding="utf-8") as f:
                data = json.load(f)
    if data:
        _map = {x["anilist_id"]: x.get("tvdb_id") or x.get("thetvdb_id")
                for x in data if x.get("anilist_id") and (x.get("tvdb_id") or x.get("thetvdb_id"))}
        _tmdb.clear()
        _mal_map.clear()
        _mal_tmdb.clear()
        _tmdb_movie.clear()
        for x in data:
            mv = x.get("themoviedb_id")
            mv = mv.get("movie") if isinstance(mv, dict) else None
            if x.get("anilist_id") and mv:
                try:
                    _tmdb_movie[x["anilist_id"]] = int(mv)
                except (TypeError, ValueError):
                    pass
            t = x.get("themoviedb_id")
            t = t.get("tv") if isinstance(t, dict) else None
            tv = x.get("tvdb_id") or x.get("thetvdb_id")
            entry = (int(t), (x.get("season") or {}).get("tmdb")) if t else None
            if x.get("anilist_id") and entry:
                _tmdb[x["anilist_id"]] = entry
            if x.get("mal_id"):
                if tv:
                    _mal_map[x["mal_id"]] = tv
                if entry:
                    _mal_tmdb[x["mal_id"]] = entry
        log.info("Anime map: %d AniList ids with a TVDB id", len(_map))


def _ids(item):
    """(anilist id, mal id) for an item from its fields or key."""
    key = str(item.get("key", ""))
    aid = item.get("anilist_id") or (int(key[8:]) if key.startswith("anilist:") else None)
    mid = item.get("mal_id") or (int(key[4:]) if key.startswith("mal:") else None)
    return aid, mid


def mapped_tvdb(item):
    aid, mid = _ids(item)
    v = (_map.get(aid) if aid else None) or (_mal_map.get(mid) if mid else None)
    try:
        return int(v) if v else None
    except (TypeError, ValueError):
        return None


def mapped_tmdb_movie(item):
    """TMDB movie id for an AniList anime movie, from the anime map."""
    aid, _ = _ids(item)
    return _tmdb_movie.get(aid) if aid else None


def movie_tmdb(item):
    return item.get("tmdb_id") or item["info"].get("tmdb_id") or mapped_tmdb_movie(item)


def mapped_tmdb(item):
    """(tmdb tv id, season) from the anime map, or (None, None)."""
    aid, mid = _ids(item)
    return (_tmdb.get(aid) if aid else None) or (_mal_tmdb.get(mid) if mid else None) or (None, None)


# ---------------------------------------------------------------- TheTVDB ids that don't exist

def bad_tvdb():
    return set(json.loads(db.kv_get("bad_tvdb", "[]")))


def mark_bad(tvdb_id, title=""):
    bad = bad_tvdb()
    bad.add(int(tvdb_id))
    db.kv_set("bad_tvdb", json.dumps(sorted(bad)))
    log.warning("TheTVDB id %s (%s) doesn't exist; matching by title instead", tvdb_id, title)


def good(tvdb_id):
    return tvdb_id if tvdb_id and int(tvdb_id) not in bad_tvdb() else None


# ---------------------------------------------------------------- helpers

def _year(item):
    d = item.get("start_date")
    return int(d[:4]) if d and d[:4].isdigit() else None


def _aired_long_ago(item):
    d = item.get("start_date")
    if not d or len(d) < 7:
        return False
    try:
        y, m = int(d[:4]), int(d[5:7])
        day = int(d[8:10]) if len(d) >= 10 else 28
        return (dt.date.today() - dt.date(y, m, day)).days > EXPIRE_DAYS
    except ValueError:
        return False


def classify_movie(item, lib, rlib):
    tmdb = movie_tmdb(item)
    if tmdb and tmdb in rlib.tmdb:
        return "covered", f"already in Radarr as {rlib.tmdb[tmdb]['title']}"
    m = rlib.by_title([item["title"], *item["alt_titles"]], _year(item))
    if m:
        return "covered", f"already in Radarr as {m['title']}"
    col = item["info"].get("collection")
    if col and col in rlib.collections:
        owned = rlib.collections[col]["title"]
        if config.AUTO_APPROVE_SEQUELS:
            return "approved", f"sequel of {owned} (in Radarr)"
        return "new", f"sequel of {owned} (in Radarr)"
    for rel in item["info"].get("relations") or []:  # anime movie of a show you have
        rt = _map.get(rel["anilist_id"])
        parent = lib.tvdb.get(int(rt)) if rt else None
        parent = parent or lib.by_title(*rel["titles"])
        if parent:
            return "new", f"movie of {parent['title']} (in Sonarr)"
    if item["info"].get("anime"):
        if item["popularity"] < config.ANIME_MIN_POPULARITY_DM:
            return "quiet", "below the DM popularity threshold"
    elif item["popularity"] < config.MOVIE_MIN_POPULARITY_DM:
        return "quiet", "below the DM popularity threshold"
    return "new", None


def classify_new(item, lib, rlib=None):
    """Starting status for a show we haven't seen before, plus a reason."""
    if item["kind"] == "movie":
        return classify_movie(item, lib, rlib or radarr._Empty())
    tvdb = item.get("tvdb_id")
    if tvdb and tvdb in lib.tvdb:
        return "covered", f"already in Sonarr as {lib.tvdb[tvdb]['title']}"
    s = lib.by_title(item["title"], *item["alt_titles"])
    if s:
        return "covered", f"already in Sonarr as {s['title']}"
    for rel in item["info"].get("relations") or []:
        if rel["type"] not in SEQUEL_RELATIONS:
            continue
        rt = _map.get(rel["anilist_id"])
        parent = lib.tvdb.get(int(rt)) if rt else None
        parent = parent or lib.by_title(*rel["titles"])
        if parent:
            if config.AUTO_APPROVE_SEQUELS:
                return "approved", f"sequel of {parent['title']} (in Sonarr)"
            return "new", f"sequel of {parent['title']} (in Sonarr)"
    if item["kind"] == "anime" and item["popularity"] < config.ANIME_MIN_POPULARITY_DM:
        return "quiet", "below the DM popularity threshold"
    return "new", None


# ---------------------------------------------------------------- scrape

def scrape():
    refresh_mapping()
    lib = sonarr.library()
    rlib = radarr.library()
    found = {"anime": 0, "tv": 0, "movie": 0}
    added, sequels = 0, []
    first_run = not db.kv_get("first_scrape_done")
    first_movies = radarr.enabled() and not db.kv_get("first_movie_scrape_done")

    seen = set()

    def handle(item):
        nonlocal added
        seen.add(item["key"])
        found[item["kind"]] += 1
        if item["kind"] == "anime":
            item["tvdb_id"] = mapped_tvdb(item)
        if item["kind"] == "movie":
            item["tmdb_id"] = movie_tmdb(item)
        if db.get(item["key"]):
            db.upsert_seen(item["key"], item["kind"], item["title"], item["alt_titles"],
                           item["start_date"], item["popularity"], item["info"],
                           item.get("tvdb_id"), "unused", item.get("tmdb_id"))
            return
        status, reason = classify_new(item, lib, rlib)
        if status == "new" and (first_run or (item["kind"] == "movie" and first_movies)):
            status, reason = "backlog", "found on the first run"
        db.upsert_seen(item["key"], item["kind"], item["title"], item["alt_titles"],
                       item["start_date"], item["popularity"], item["info"],
                       item.get("tvdb_id"), status, item.get("tmdb_id"))
        if reason:
            db.set_fields(item["key"], reason=reason)
        added += 1
        if status == "approved":
            sequels.append(item["title"])

    for item in sources.anilist_upcoming():
        handle(item)
    # MyAnimeList: only shows AniList doesn't already have
    known_mal = {it["info"].get("mal_id") for it in db.by_status()} - {None}
    mal_new = 0
    for item in sources.mal_upcoming():
        if item["mal_id"] in known_mal:
            continue
        if item["key"] not in seen and not db.get(item["key"]):
            mal_new += 1
        handle(item)
    if mal_new:
        log.info("MyAnimeList added %d shows AniList doesn't list", mal_new)
    try:
        for item in sources.tmdb_upcoming():
            handle(item)
    except Exception as e:
        log.warning("TV scrape failed: %s", e)
    if radarr.enabled():
        try:
            for item in sources.anilist_movies():
                handle(item)
        except Exception as e:
            log.warning("Anime movie scrape failed: %s", e)
        try:
            for item in sources.tmdb_movies():
                handle(item)
        except Exception as e:
            log.warning("Movie scrape failed: %s", e)
    try:
        check_cancelled(seen)
    except Exception as e:
        log.warning("Cancelled check failed: %s", e)

    db.kv_set("scraped_at", time.time())
    log.info("Scrape: %d anime, %d TV, %d movies announced; %d new to us",
             found["anime"], found["tv"], found["movie"], added)
    if sequels and db.kv_get("first_scrape_done"):
        dm.note(f"Auto-approved {len(sequels)} new season(s)/sequel(s) of things you have: "
                + ", ".join(sequels[:15]) + (" …" if len(sequels) > 15 else "")
                + f"\nFull list: {config.SITE_URL}/#approved")
    if first_run:
        n = len(db.by_status("backlog"))
        dm.note(f"{config.APP_NAME} is running. {n} upcoming shows you don't have are waiting on "
                f"the web page (no DM for each): {config.SITE_URL}/ . From now on, each newly "
                "announced show gets its own DM.")
    if first_movies and not first_run:
        n = len([it for it in db.by_status("backlog") if it["kind"] == "movie"])
        dm.note(f"{config.APP_NAME} now watches movies too (Radarr). {n} upcoming movies you don't have "
                f"are waiting on the web page (no DM for each): {config.SITE_URL}/ . From now on, each "
                "newly announced movie gets its own DM.")
    db.kv_set("first_scrape_done", 1)
    if first_movies and found["movie"]:
        db.kv_set("first_movie_scrape_done", 1)
    return added


# ---------------------------------------------------------------- cancelled shows

ACTIVE = ("new", "backlog", "undecided", "quiet", "pending", "approved", "listed")


def check_cancelled(seen):
    """Shows we track that dropped out of the upcoming feeds: ask whether they were cancelled."""
    gone = [it for it in db.by_status(*ACTIVE) if it["key"] not in seen]
    anilist = {int(it["key"][8:]): it for it in gone if it["key"].startswith("anilist:")}
    if anilist:
        for aid, status in sources.anilist_status(anilist).items():
            if status == "CANCELLED":
                cancel_item(anilist[aid], "cancelled (AniList)")
    from . import seerr
    for it in gone:
        tmdb = it["info"].get("tmdb_id")
        if it["kind"] not in ("tv", "movie") or not tmdb or it["key"].startswith("anilist:"):
            continue
        try:
            d = seerr.tv(tmdb) if it["kind"] == "tv" else seerr.movie(tmdb)
            if (d.get("status") or "").lower() in ("canceled", "cancelled"):
                cancel_item(it, "cancelled (TMDB)")
        except Exception:
            pass


def cancel_item(item, reason):
    db.set_fields(item["key"], status="cancelled", reason=reason)
    log.info("Cancelled: %s", item["title"])
    from . import notify
    for r in db.requests_where(status="held", item_key=item["key"]):
        db.request_set(r["id"], status="cancelled", message="The show was cancelled")
        notify.tell(r["seerr_id"], f"Cancelled: {item['title']}",
                    "Sorry, this show was cancelled before it aired, so your request was closed.",
                    image=item["info"].get("image"))


# ---------------------------------------------------------------- match

def match_movie(item, rlib):
    """Movie version of the match step. Returns True if it went on the Radarr list."""
    key, status = item["key"], item["status"]
    tmdb = movie_tmdb(item)
    if tmdb and tmdb in rlib.tmdb:
        sequel = (item.get("reason") or "").startswith("sequel")
        name = rlib.tmdb[tmdb]["title"]
        if status in ("approved", "listed") and not sequel:
            db.set_fields(key, status="added", tmdb_id=tmdb, reason=f"in Radarr as {name}")
            dm.note(f"✅ Added to Radarr: **{item['title']}**", reply_to=item.get("dm_message"))
        else:
            db.set_fields(key, status="covered", tmdb_id=tmdb, reason=f"in Radarr as {name}")
        return False
    if status == "approved":
        if not tmdb:
            hit = radarr.find_tmdb([item["title"], *item["alt_titles"]], _year(item))
            tmdb = hit[0] if hit else None
        if tmdb:
            db.set_fields(key, status="listed", tmdb_id=tmdb, listed_at=time.time())
            log.info("Listed for Radarr: %s (tmdb %s)", item["title"], tmdb)
            return True
        if _aired_long_ago(item):
            db.set_fields(key, status="expired", reason="released with no TMDB match")
    elif tmdb and tmdb != item.get("tmdb_id"):
        db.set_fields(key, tmdb_id=tmdb)
    return False


def match():
    refresh_mapping()
    lib = sonarr.library()
    rlib = radarr.library()
    newly_listed = movies_listed = 0
    stale = time.time() - 1800
    for item in db.by_status(*ACTIVE):
        key, status = item["key"], item["status"]
        if item["kind"] == "movie":
            if radarr.enabled():
                movies_listed += match_movie(item, rlib)
            continue
        tvdb = good(item.get("tvdb_id")) or (good(mapped_tvdb(item)) if item["kind"] == "anime" else None)
        if item.get("tvdb_id") and not tvdb:
            db.set_fields(key, tvdb_id=None)

        if tvdb and tvdb in lib.tvdb:
            sequel = (item.get("reason") or "").startswith("sequel")
            if status in ("approved", "listed") and not sequel:
                db.set_fields(key, status="added", tvdb_id=tvdb,
                              reason=f"in Sonarr as {lib.tvdb[tvdb]['title']}")
                dm.note(f"✅ Added to Sonarr: **{item['title']}**", reply_to=item.get("dm_message"))
            else:
                db.set_fields(key, status="covered", tvdb_id=tvdb,
                              reason=f"in Sonarr as {lib.tvdb[tvdb]['title']}")
            continue

        if status == "listed" and (item.get("listed_at") or 0) < stale and not sonarr.tvdb_exists(tvdb):
            # Sonarr couldn't add it: the id is gone from TheTVDB
            mark_bad(tvdb, item["title"])
            db.set_fields(key, status="approved", tvdb_id=None, reason="TheTVDB id was removed; re-matching")
            continue

        if status == "approved":
            if tvdb and not sonarr.tvdb_exists(tvdb):
                mark_bad(tvdb, item["title"])
                tvdb = None
            if not tvdb:
                hit = sonarr.find_tvdb([item["title"], *item["alt_titles"]], _year(item))
                tvdb = hit[0] if hit else None
            if tvdb:
                db.set_fields(key, status="listed", tvdb_id=tvdb, listed_at=time.time())
                newly_listed += 1
                log.info("Listed for Sonarr: %s (tvdb %s)", item["title"], tvdb)
            elif _aired_long_ago(item):
                db.set_fields(key, status="expired", reason="aired with no TheTVDB match")
        elif tvdb and tvdb != item.get("tvdb_id"):
            db.set_fields(key, tvdb_id=tvdb)

    try:
        from . import titles
        titles.refresh()
    except Exception:
        log.exception("English titles failed")
    try:
        from . import userreq
        userreq.process_held()
    except Exception:
        log.exception("filing held requests failed")
    db.kv_set("matched_at", time.time())
    if newly_listed:
        sonarr.sync_lists()
    if movies_listed:
        radarr.sync_lists()
    return newly_listed + movies_listed


# ---------------------------------------------------------------- approvals

def approve(key):
    item = db.get(key)
    if not item or item["status"] in ("added", "covered"):
        return
    if item["status"] in ("approved", "listed"):
        return
    if item["kind"] == "movie":
        tmdb = movie_tmdb(item)
        if tmdb:
            db.set_fields(key, status="listed", prev_status=item["status"], tmdb_id=tmdb, listed_at=time.time())
            radarr.sync_lists()
        else:
            db.set_fields(key, status="approved", prev_status=item["status"])
        return
    tvdb = good(item.get("tvdb_id"))
    if tvdb and not sonarr.tvdb_exists(tvdb):
        mark_bad(tvdb, item["title"])
        tvdb = None
    if tvdb:
        db.set_fields(key, status="listed", prev_status=item["status"], listed_at=time.time())
        sonarr.sync_lists()
    else:
        db.set_fields(key, status="approved", prev_status=item["status"], tvdb_id=None)


def skip(key):
    item = db.get(key)
    if item and item["status"] not in ("added", "covered", "skipped"):
        db.set_fields(key, status="skipped", prev_status=item["status"])


UNDOABLE = ("skipped", "approved", "listed", "expired")


def undo(key):
    """Put a skipped/approved show back to where it was before the decision.
    A show decided by DM reaction comes back as 'undecided' (web page only), because the
    old reaction is still on the DM and would otherwise decide it again."""
    item = db.get(key)
    if not item or item["status"] not in UNDOABLE:
        return None
    prev = item.get("prev_status")
    if prev in (None, "pending", "approved", "listed", "skipped", "expired"):
        prev = "undecided"
    db.set_fields(key, status=prev, prev_status=None, reason=item.get("reason") if prev != "undecided"
                  else "decision undone")
    return prev


def poll_dms():
    if not dm.enabled():
        return
    for item in db.by_status("pending"):
        try:
            verdict = dm.decision(item["dm_channel"], item["dm_message"])
        except net.HTTPError as e:
            if e.status == 404:  # DM deleted: put it back in the queue
                db.set_fields(item["key"], status="new", dm_channel=None, dm_message=None)
            continue
        if verdict == "yes":
            approve(item["key"])
        elif verdict == "no":
            skip(item["key"])
    for item in db.by_status("new")[: config.DMS_PER_TICK]:
        ch, mid = dm.post_item(item)
        db.set_fields(item["key"], status="pending", dm_channel=ch, dm_message=mid)


# ---------------------------------------------------------------- loop

def _due(kv_key, minutes):
    return time.time() - float(db.kv_get(kv_key, 0)) >= minutes * 60


def tick():
    if _due("scraped_at", config.SCRAPE_EVERY_MIN):
        scrape()
        match()
    elif _due("matched_at", config.MATCH_EVERY_MIN) or (
            float(db.kv_get("match_soon", 0) or 0) and time.time() >= float(db.kv_get("match_soon"))):
        db.kv_set("match_soon", 0)
        match()
    poll_dms()
    drip()
    if config.KUMA_PUSH_URL:
        try:
            net.get(config.KUMA_PUSH_URL, retries=0, timeout=10)
        except Exception:
            pass


def drip():
    """While shows/movies are waiting on a list, sync it every DRIP_EVERY_MIN minutes;
    each sync hands Sonarr/Radarr the next DRIP_BATCH per list."""
    listed = db.by_status("listed")
    if any(it["kind"] != "movie" for it in listed) and _due("synced_at", config.DRIP_EVERY_MIN):
        sonarr.sync_lists()
    if any(it["kind"] == "movie" for it in listed) and _due("radarr_synced_at", config.DRIP_EVERY_MIN):
        radarr.sync_lists()


def run_forever():
    while True:
        try:
            tick()
        except Exception:
            log.exception("tick failed")
        time.sleep(config.TICK_MINUTES * 60)
