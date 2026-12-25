"""Friends' requests: held until TMDB and TheTVDB list the show (movies: until TMDB lists
it, usually right away), then filed in Seerr under the requester's account so Seerr's
permissions, approvals and notifications apply."""
import logging
import threading

from . import config, db, net, notify, radarr, seerr, sonarr, watch

log = logging.getLogger("userreq")
_lock = threading.Lock()

ACTIVE = ("held", "filed", "onitsway")


def _when(item):
    d = item.get("start_date")
    return f"premieres {d}" if d else "no premiere date yet"


def request(item_key, seerr_id, user_name):
    """Record a request and try to file it right away (in the background).
    Returns (row, error_message)."""
    item = db.get(item_key)
    if not item:
        return None, "That show isn't on the list."
    if item["status"] in ("added", "covered"):
        return None, "That one's already in the library or on its way."
    old = db.request_get(item_key, seerr_id)
    if old and old["status"] in ACTIVE:
        return old, None
    row = db.request_put(item_key, seerr_id, user_name, "held",
                         "Waiting for TMDB to list it" if item["kind"] == "movie"
                         else "Waiting for TMDB and TheTVDB to list it")
    log.info("%s requested %s", user_name, item["title"])

    def go():
        r = file_one(row, first=True)
        if r and r["status"] == "held":
            where = "TMDB" if item["kind"] == "movie" else "TMDB/TheTVDB"
            notify.tell(seerr_id, f"Request received: {item['title']}",
                        f"It isn't listed on {where} yet ({_when(item)}), so Seerr can't take it "
                        f"yet. {config.APP_NAME} will send it to Seerr for you the moment it's listed; "
                        "you don't need to do anything else.",
                        image=item["info"].get("image"), url=f"{config.SITE_URL}/#mine")
    threading.Thread(target=go, daemon=True).start()
    return row, None


def cancel(item_key, seerr_id):
    row = db.request_get(item_key, seerr_id)
    if row and row["status"] == "held":
        db.request_set(row["id"], status="cancelled", message="Cancelled")
        return True
    return False


def resolve(item):
    """Find (tvdb, tmdb, tmdb_season) for an item, saving the TVDB id. Any may be None."""
    tvdb = watch.good(item.get("tvdb_id"))
    tmdb, season = None, None
    if item["kind"] == "tv":
        tmdb = item["info"].get("tmdb_id")
    else:
        tvdb = tvdb or watch.good(watch.mapped_tvdb(item))
        tmdb, season = watch.mapped_tmdb(item)
    if not tvdb:
        hit = sonarr.find_tvdb([item["title"], *item["alt_titles"]], watch._year(item))
        tvdb = hit[0] if hit else None
    if tvdb and tvdb != item.get("tvdb_id"):
        db.set_fields(item["key"], tvdb_id=tvdb)
    if not tmdb and tvdb:
        # search TMDB (through Seerr) and accept only a result whose TheTVDB link matches
        for title in [item["title"], *item["alt_titles"]][:3]:
            if not sonarr.key(title):
                continue
            try:
                for r in seerr.search_tv(title)[:5]:
                    if (seerr.tv(r["id"]).get("externalIds") or {}).get("tvdbId") == tvdb:
                        tmdb = r["id"]
                        break
            except Exception as e:
                log.info("TMDB search failed for %r: %s", title, e)
            if tmdb:
                break
    return tvdb, tmdb, season


def resolve_movie(item):
    """TMDB movie id for a movie item (saved once found), or None."""
    tmdb = watch.movie_tmdb(item)
    if not tmdb and radarr.enabled():
        hit = radarr.find_tmdb([item["title"], *item["alt_titles"]], watch._year(item))
        tmdb = hit[0] if hit else None
    if tmdb and tmdb != item.get("tmdb_id"):
        db.set_fields(item["key"], tmdb_id=tmdb)
    return tmdb


def _file_movie(row, item, first):
    title, image = item["title"], item["info"].get("image")
    tmdb = resolve_movie(item)
    if not tmdb:
        db.request_set(row["id"], message="Waiting for TMDB to list it")
        return
    d = seerr.movie(tmdb)
    if (d.get("mediaInfo") or {}).get("status") in (2, 3, 4, 5):
        db.request_set(row["id"], status="onitsway", message="Already requested or on Plex")
        notify.tell(row["seerr_id"], f"Good news: {title}",
                    "Someone already requested it (or it's on Plex), so it's on its way. "
                    "You'll be able to watch it once it's downloaded.", image=image)
        return
    if config.DRY_RUN:
        log.info("[dry run] would request movie tmdb %s for %s", tmdb, row["seerr_id"])
        return
    r = seerr.create_request(tmdb, None, row["seerr_id"], media="movie")
    pending = r.get("status") == 1
    db.request_set(row["id"], status="filed", seerr_request_id=r.get("id"),
                   message="In Seerr, waiting for approval" if pending else "In Seerr, approved")
    log.info("Filed Seerr movie request %s for %s: %s", r.get("id"), row["user_name"], title)
    notify.tell(row["seerr_id"], f"Requested in Seerr: {title}",
                (("It's listed now, so " if not first else "")
                 + f"{config.APP_NAME} sent your request to Seerr. "
                 + (f"It needs {config.ADMIN_NAME}'s approval first. " if pending else
                    "Radarr will grab it once it's out. ")
                 + config.ready_note()), image=image)


def _seasons(details, target):
    """Seasons to request: everything not already requested/on Plex, up to the announced
    season (or all, if we don't know which season was announced)."""
    listed = sorted(s["seasonNumber"] for s in details.get("seasons", []) if s.get("seasonNumber", 0) > 0)
    have = {s["seasonNumber"] for s in (details.get("mediaInfo") or {}).get("seasons", [])
            if s.get("status") in (2, 3, 4, 5)}
    if target and target not in listed:
        return None, listed, have
    wanted = [n for n in listed if not target or n <= target]
    return [n for n in wanted if n not in have], listed, have


def file_one(row, first=False):
    with _lock:
        row = db.request_get(row["item_key"], row["seerr_id"])
        if not row or row["status"] != "held":
            return row
        item = db.get(row["item_key"])
        if not item:
            return row
        title, image = item["title"], item["info"].get("image")
        try:
            if item["kind"] == "movie":
                _file_movie(row, item, first)
                return db.request_get(row["item_key"], row["seerr_id"])
            tvdb, tmdb, season = resolve(item)
            if not tmdb:
                db.request_set(row["id"], message="Waiting for TMDB to list it")
                return db.request_get(row["item_key"], row["seerr_id"])
            d = seerr.tv(tmdb)
            if not (d.get("externalIds") or {}).get("tvdbId"):
                db.request_set(row["id"], message="On TMDB, waiting for its TheTVDB link")
                return db.request_get(row["item_key"], row["seerr_id"])
            missing, listed, have = _seasons(d, season)
            if missing is None:
                db.request_set(row["id"], message=f"Waiting for season {season} to be listed on TMDB")
                return db.request_get(row["item_key"], row["seerr_id"])
            if not missing:
                db.request_set(row["id"], status="onitsway", message="Already requested or on Plex")
                notify.tell(row["seerr_id"], f"Good news: {title}",
                            "Someone already requested it (or it's on Plex), so it's on its way. "
                            "You'll be able to watch it once it's downloaded.", image=image)
                return db.request_get(row["item_key"], row["seerr_id"])
            if config.DRY_RUN:
                log.info("[dry run] would request tmdb %s seasons %s for %s", tmdb, missing, row["seerr_id"])
                return row
            r = seerr.create_request(tmdb, missing, row["seerr_id"])
            pending = r.get("status") == 1
            seasons_txt = ", ".join(map(str, missing))
            db.request_set(row["id"], status="filed", seerr_request_id=r.get("id"),
                           message=("In Seerr, waiting for approval" if pending else "In Seerr, approved")
                           + f" (season {seasons_txt})")
            log.info("Filed Seerr request %s for %s: %s seasons %s", r.get("id"), row["user_name"], title, missing)
            notify.tell(row["seerr_id"], f"Requested in Seerr: {title}",
                        (("It's listed now, so " if not first else "")
                         + f"{config.APP_NAME} sent your request to Seerr (season {seasons_txt}). "
                         + (f"It needs {config.ADMIN_NAME}'s approval first. " if pending else "It'll download automatically. ")
                         + config.ready_note()), image=image)
        except net.HTTPError as e:
            if 400 <= e.status < 500:
                msg = _seerr_error(e)
                db.request_set(row["id"], status="failed", message=msg)
                notify.tell(row["seerr_id"], f"Couldn't request {title}", f"Seerr said: {msg}", image=image)
            else:
                log.warning("Seerr error filing %s: %s", title, e)
        except Exception:
            log.exception("Filing request %s failed", row["id"])
        return db.request_get(row["item_key"], row["seerr_id"])


def _seerr_error(e):
    import json
    try:
        return json.loads(e.body).get("message") or f"HTTP {e.status}"
    except Exception:
        return f"HTTP {e.status}"


def process_held():
    for row in db.requests_where(status="held"):
        file_one(row)
