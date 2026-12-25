"""English display titles for anime.

AniList often has no English title before a show airs, so the card would show romaji
("Tensei Shitara Ken Deshita 3rd Season"). When AniList has none, the English name comes
from TMDB (through Seerr, via the anime map) or TheTVDB (through Sonarr), with the season or
part carried over ("Reincarnated as a Sword Season 3"). Results are cached for a week."""
import logging
import re
import time

from . import db

log = logging.getLogger("titles")

TTL = 7 * 86400
ROMAN = {"II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6}


def _table():
    db.conn().execute("CREATE TABLE IF NOT EXISTS en_titles (key TEXT PRIMARY KEY, title TEXT, "
                      "source TEXT, at REAL)")


def cached(key):
    _table()
    r = db.conn().execute("SELECT title, at FROM en_titles WHERE key=?", (key,)).fetchone()
    return (r["title"], r["at"]) if r else (None, 0)


def all_cached():
    _table()
    return {r["key"]: r["title"] for r in db.conn().execute("SELECT key, title FROM en_titles WHERE title IS NOT NULL")}


def _store(key, title, source):
    with db._lock:
        db.conn().execute("INSERT OR REPLACE INTO en_titles VALUES (?,?,?,?)", (key, title, source, time.time()))
        db.conn().commit()


def suffix(romaji):
    """' Season 3', ' Part 2', ' Season 2 Part 2' or '' from a romaji/original title."""
    t = romaji or ""
    season = None
    m = re.search(r"(\d+)\s*(?:st|nd|rd|th)\s+season|season\s+(\d+)|(\d+)\s*期", t, re.I)
    if m:
        season = int(next(g for g in m.groups() if g))
    else:
        m = re.search(r"\b(II|III|IV|V|VI)\b", t)
        if m:
            season = ROMAN[m.group(1)]
        else:
            m = re.search(r"\s(\d)$", t.strip())
            if m and int(m.group(1)) > 1:
                season = int(m.group(1))
    part = re.search(r"(?:part|cour)\s*(\d+)", t, re.I)
    out = f" Season {season}" if season and season > 1 else ""
    if not out and re.search(r"final season", t, re.I):
        out = " Final Season"
    if part and int(part.group(1)) > 1:
        out += f" Part {part.group(1)}"
    return out


def _latin(s):
    letters = [c for c in s if c.isalpha()]
    return bool(letters) and sum(c.isascii() for c in letters) / len(letters) > 0.9


def _with_suffix(name, romaji):
    if re.search(r"season|part|cour|\b(II|III|IV)\b", name, re.I):
        return name
    sfx = suffix(romaji)
    if not sfx:
        # keep an arc subtitle ("Jujutsu Kaisen: Shimetsu Kaiyuu - Kouhen") so sequels stay distinguishable
        m = re.search(r":\s*(.+)$", romaji or "")
        if m and m.group(1).lower() not in name.lower():
            return f"{name}: {m.group(1).strip()}"
    return name + sfx


def english(item):
    """Best English title for an anime item (no network if AniList already had one)."""
    from . import seerr, sonarr, watch
    if item["info"].get("has_en"):
        return None
    if item["kind"] == "movie" and item["info"].get("anime"):
        tmdb = watch.movie_tmdb(item)
        if tmdb:
            try:
                name = seerr.movie(tmdb).get("title") or ""
                if name and _latin(name):
                    return name, "TMDB"
            except Exception as e:
                log.debug("tmdb movie %s: %s", tmdb, e)
        return None
    if item["kind"] != "anime":
        return None
    tmdb, _ = watch.mapped_tmdb(item)
    if tmdb:
        try:
            name = seerr.tv(tmdb).get("name") or ""
            if name and _latin(name):
                return _with_suffix(name, item["title"]), "TMDB"
        except Exception as e:
            log.debug("tmdb %s: %s", tmdb, e)
    tvdb = watch.good(item.get("tvdb_id")) or watch.good(watch.mapped_tvdb(item))
    if tvdb:
        try:
            r = sonarr.lookup(f"tvdb:{tvdb}")
            name = r[0]["title"] if r else ""
            name = re.sub(r"\s*\(\d{4}\)$", "", name)
            if name and _latin(name):
                return _with_suffix(name, item["title"]), "TheTVDB"
        except Exception as e:
            log.debug("tvdb %s: %s", tvdb, e)
    return None


def refresh(limit=150):
    """Fill in missing or week-old English titles (bounded per pass)."""
    _table()
    done = 0
    for it in db.by_status():
        anime = it["kind"] == "anime" or (it["kind"] == "movie" and it["info"].get("anime"))
        if not anime or it["info"].get("has_en"):
            continue
        title, at = cached(it["key"])
        if time.time() - at < TTL:
            continue
        res = english(it)
        _store(it["key"], res[0] if res else None, res[1] if res else None)
        done += 1
        if done >= limit:
            break
    if done:
        log.info("English titles checked for %d shows", done)
