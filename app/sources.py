"""Where announcements come from: AniList (anime series and movies) and TMDB via Seerr
(TV and movies)."""
import logging
import re
import time

from . import config, labels, net

log = logging.getLogger("sources")

ANILIST_URL = "https://graphql.anilist.co"
ANILIST_QUERY = """
query ($page: Int, $formats: [MediaFormat]) {
  Page(page: $page, perPage: 50) {
    pageInfo { hasNextPage }
    media(type: ANIME, status: NOT_YET_RELEASED, format_in: $formats,
          sort: POPULARITY_DESC, isAdult: false) {
      id
      idMal
      title { romaji english native }
      synonyms
      format
      startDate { year month day }
      season
      seasonYear
      popularity
      genres
      source
      tags { name rank isMediaSpoiler }
      countryOfOrigin
      siteUrl
      coverImage { large }
      description(asHtml: false)
      studios(isMain: true) { nodes { name } }
      relations {
        edges {
          relationType
          node { id type format title { romaji english } }
        }
      }
    }
  }
}
"""

TMDB_GENRES = {
    10759: "Action & Adventure", 16: "Animation", 35: "Comedy", 80: "Crime",
    99: "Documentary", 18: "Drama", 10751: "Family", 10762: "Kids", 9648: "Mystery",
    10763: "News", 10764: "Reality", 10765: "Sci-Fi & Fantasy", 10766: "Soap",
    10767: "Talk", 10768: "War & Politics", 37: "Western",
}


def _date(sd):
    y, m, d = sd.get("year"), sd.get("month"), sd.get("day")
    if not y:
        return None
    if not m:
        return f"{y:04d}"
    if not d:
        return f"{y:04d}-{m:02d}"
    return f"{y:04d}-{m:02d}-{d:02d}"


def _clean(text, limit=400):
    text = re.sub(r"<[^>]+>", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


def anilist_upcoming(max_pages=40, formats=None, kind="anime"):
    """Yield normalized dicts for every not-yet-released anime series on AniList
    (or anime movies, with formats=["MOVIE"], kind="movie")."""
    formats = formats or config.ANIME_FORMATS
    page = 1
    while page <= max_pages:
        data = net.request(
            "POST", ANILIST_URL,
            data={"query": ANILIST_QUERY,
                  "variables": {"page": page, "formats": formats}},
        )
        p = data["data"]["Page"]
        for m in p["media"]:
            t = m["title"]
            title = t.get("english") or t.get("romaji") or t.get("native")
            alts = [x for x in [t.get("english"), t.get("romaji"), t.get("native"),
                                *(m.get("synonyms") or [])] if x and x != title]
            rels = []
            for e in (m.get("relations") or {}).get("edges", []):
                n = e["node"]
                if n.get("type") != "ANIME":
                    continue
                rels.append({
                    "type": e["relationType"], "anilist_id": n["id"], "format": n.get("format"),
                    "titles": [x for x in [n["title"].get("english"), n["title"].get("romaji")] if x],
                })
            yield {
                "key": f"anilist:{m['id']}",
                "kind": kind,
                "anilist_id": m["id"],
                "mal_id": m.get("idMal"),
                "title": title,
                "alt_titles": alts,
                "start_date": _date(m.get("startDate") or {}),
                "popularity": m.get("popularity") or 0,
                "info": {
                    "format": m.get("format"),
                    "season": f"{(m.get('season') or '').title()} {m.get('seasonYear') or ''}".strip(),
                    "genres": m.get("genres") or [],
                    "studio": ", ".join(s["name"] for s in (m.get("studios") or {}).get("nodes", [])),
                    "country": m.get("countryOfOrigin"),
                    "url": m.get("siteUrl"),
                    "image": (m.get("coverImage") or {}).get("large"),
                    "overview": _clean(m.get("description")),
                    "relations": rels,
                    "mal_id": m.get("idMal"),
                    "labels": labels.from_anilist(m),
                    "has_en": bool(t.get("english")),
                    **({"anime": True} if kind == "movie" else {}),
                },
            }
        if not p["pageInfo"]["hasNextPage"]:
            break
        page += 1
        time.sleep(2.5)  # AniList allows ~30 requests/minute


def _seerr(path):
    return net.get(config.SEERR_URL + "/api/v1" + path,
                   headers={"X-Api-Key": config.SEERR_API_KEY})


def tmdb_upcoming():
    """Yield normalized dicts for upcoming TV premieres (TMDB, through Seerr).
    Japanese-language shows are skipped here: AniList covers anime better."""
    if not config.SEERR_API_KEY:
        log.warning("No Seerr API key; skipping TV")
        return
    langs = set(config.TV_LANGUAGES)
    excluded = {g.lower() for g in config.TV_EXCLUDE_GENRES}
    page, total = 1, 1
    while page <= min(total, config.TV_MAX_PAGES):
        d = _seerr(f"/discover/tv/upcoming?page={page}")
        total = d.get("totalPages") or 1
        for r in d.get("results", []):
            if r.get("originalLanguage") not in langs:
                continue
            genres = [TMDB_GENRES.get(g, str(g)) for g in r.get("genreIds") or []]
            if excluded & {g.lower() for g in genres}:
                continue
            if (r.get("popularity") or 0) < config.TV_MIN_POPULARITY:
                continue
            tvdb, network, overview = None, "", r.get("overview") or ""
            try:
                det = _seerr(f"/tv/{r['id']}")
                tvdb = (det.get("externalIds") or {}).get("tvdbId")
                network = ", ".join(n.get("name", "") for n in det.get("networks") or [])
                overview = det.get("overview") or overview
            except Exception as e:  # details are a bonus; keep going
                log.info("Seerr details failed for tmdb %s: %s", r.get("id"), e)
            name = r.get("name") or r.get("originalName")
            yield {
                "key": f"tmdb:{r['id']}",
                "kind": "tv",
                "title": name,
                "alt_titles": [x for x in [r.get("originalName")] if x and x != name],
                "start_date": r.get("firstAirDate") or None,
                "popularity": r.get("popularity") or 0,
                "tvdb_id": tvdb or None,
                "info": {
                    "genres": genres,
                    "studio": network,
                    "url": f"https://www.themoviedb.org/tv/{r['id']}",
                    "image": f"https://image.tmdb.org/t/p/w342{r['posterPath']}" if r.get("posterPath") else None,
                    "overview": _clean(overview),
                    "tmdb_id": r["id"],
                },
            }
            time.sleep(0.2)
        page += 1


TMDB_MOVIE_GENRES = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy", 80: "Crime", 99: "Documentary",
    18: "Drama", 10751: "Family", 14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music",
    9648: "Mystery", 10749: "Romance", 878: "Science Fiction", 10770: "TV Movie", 53: "Thriller",
    10752: "War", 37: "Western",
}


def anilist_movies():
    """Upcoming anime movies (AniList format MOVIE)."""
    yield from anilist_upcoming(max_pages=8, formats=["MOVIE"], kind="movie")


def tmdb_movies():
    """Yield normalized dicts for upcoming movies (TMDB, through Seerr). Japanese animation is
    skipped here (AniList covers anime movies, with better titles and tags)."""
    if not config.SEERR_API_KEY:
        return
    langs = set(config.TV_LANGUAGES)
    excluded = {g.lower() for g in config.MOVIE_EXCLUDE_GENRES}
    page, total = 1, 1
    while page <= min(total, config.MOVIE_MAX_PAGES):
        d = _seerr(f"/discover/movies/upcoming?page={page}")
        total = d.get("totalPages") or 1
        for r in d.get("results", []):
            if r.get("originalLanguage") not in langs:
                continue
            genres = [TMDB_MOVIE_GENRES.get(g, str(g)) for g in r.get("genreIds") or []]
            if excluded & {g.lower() for g in genres}:
                continue
            if (r.get("popularity") or 0) < config.MOVIE_MIN_POPULARITY:
                continue
            studio, overview, collection, status = "", r.get("overview") or "", None, None
            try:
                det = _seerr(f"/movie/{r['id']}")
                studio = ", ".join(c.get("name", "") for c in (det.get("productionCompanies") or [])[:3])
                overview = det.get("overview") or overview
                collection = (det.get("collection") or {}).get("id")
                status = det.get("status")
            except Exception as e:
                log.info("Seerr details failed for tmdb movie %s: %s", r.get("id"), e)
            name = r.get("title") or r.get("originalTitle")
            yield {
                "key": f"tmdbmovie:{r['id']}",
                "kind": "movie",
                "title": name,
                "alt_titles": [x for x in [r.get("originalTitle")] if x and x != name],
                "start_date": r.get("releaseDate") or None,
                "popularity": r.get("popularity") or 0,
                "tmdb_id": r["id"],
                "info": {
                    "genres": genres,
                    "studio": studio,
                    "url": f"https://www.themoviedb.org/movie/{r['id']}",
                    "image": f"https://image.tmdb.org/t/p/w342{r['posterPath']}" if r.get("posterPath") else None,
                    "overview": _clean(overview),
                    "tmdb_id": r["id"],
                    "collection": collection,
                    "tmdb_status": status,
                },
            }
            time.sleep(0.2)
        page += 1


ANILIST_STATUS_QUERY = """
query ($ids: [Int]) {
  Page(page: 1, perPage: 50) { media(id_in: $ids, type: ANIME) { id status } }
}
"""


def anilist_status(ids):
    """{anilist id: status} for up to any number of ids (50 per request)."""
    out, ids = {}, list(ids)
    for i in range(0, len(ids), 50):
        d = net.request("POST", ANILIST_URL, data={"query": ANILIST_STATUS_QUERY,
                                                   "variables": {"ids": ids[i:i + 50]}})
        for m in d["data"]["Page"]["media"]:
            out[m["id"]] = m["status"]
        time.sleep(2.5)
    return out


# ---------------------------------------------------------------- MyAnimeList

MAL_API = "https://api.myanimelist.net/v2"
JIKAN = "https://api.jikan.moe/v4"
MAL_FIELDS = ("alternative_titles,start_date,status,media_type,genres,studios,num_list_users,"
              "synopsis,main_picture")


def _seasons_ahead(n=4):
    import datetime as dt
    t = dt.date.today()
    names = ["winter", "spring", "summer", "fall"]
    y, q = t.year, (t.month - 1) // 3
    out = []
    for _ in range(n):
        out.append((y, names[q]))
        q += 1
        if q == 4:
            y, q = y + 1, 0
    return out


def _mal_item(mal_id, title, alts, start, members, genres, studios, url, image, overview, extra=()):
    return {
        "key": f"mal:{mal_id}", "kind": "anime", "mal_id": mal_id,
        "title": title, "alt_titles": [a for a in alts if a and a != title],
        "start_date": start, "popularity": round((members or 0) * 0.5),  # MAL member counts run ~2x AniList's
        "info": {"genres": genres, "studio": ", ".join(studios), "url": url, "image": image,
                 "overview": _clean(overview), "source": "MyAnimeList", "relations": [],
                 "labels": labels.derive([*genres, *extra]),
                 "has_en": bool(title) and title not in alts},
    }


def mal_upcoming():
    """Not-yet-aired TV/ONA anime from MyAnimeList: the official API if MAL_CLIENT_ID is set,
    otherwise the community Jikan API. Skips quietly if neither answers."""
    try:
        if config.MAL_CLIENT_ID:
            yield from _mal_official()
        else:
            yield from _jikan()
    except Exception as e:
        log.warning("MyAnimeList source unavailable: %s", e)


def _mal_official():
    h = {"X-MAL-CLIENT-ID": config.MAL_CLIENT_ID}
    for y, season in _seasons_ahead():
        d = net.get(f"{MAL_API}/anime/season/{y}/{season}?limit=500&fields={MAL_FIELDS}", headers=h, timeout=30)
        for row in d.get("data", []):
            a = row["node"]
            if a.get("status") != "not_yet_aired" or a.get("media_type") not in ("tv", "ona"):
                continue
            alt = a.get("alternative_titles") or {}
            yield _mal_item(a["id"], alt.get("en") or a["title"], [a["title"], alt.get("ja"), *(alt.get("synonyms") or [])],
                            a.get("start_date"), a.get("num_list_users"),
                            [g["name"] for g in a.get("genres") or []], [s["name"] for s in a.get("studios") or []],
                            f"https://myanimelist.net/anime/{a['id']}", (a.get("main_picture") or {}).get("large"),
                            a.get("synopsis"))
        time.sleep(1)


def _jikan():
    page = 1
    while page <= 10:
        d = net.get(f"{JIKAN}/seasons/upcoming?page={page}", timeout=20, retries=1)
        for a in d.get("data", []):
            if a.get("type") not in ("TV", "ONA"):
                continue
            start = ((a.get("aired") or {}).get("from") or "")[:10] or None
            yield _mal_item(a["mal_id"], a.get("title_english") or a["title"],
                            [a["title"], a.get("title_japanese"), *(a.get("title_synonyms") or [])],
                            start, a.get("members"), [g["name"] for g in a.get("genres") or []],
                            [s["name"] for s in a.get("studios") or []], a.get("url"),
                            ((a.get("images") or {}).get("jpg") or {}).get("large_image_url"), a.get("synopsis"),
                            [x["name"] for k in ("themes", "demographics", "explicit_genres") for x in a.get(k) or []])
        if not (d.get("pagination") or {}).get("has_next_page"):
            break
        page += 1
        time.sleep(1.2)  # Jikan allows ~1 request/second
