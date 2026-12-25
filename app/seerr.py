"""Seerr access: users (for sign-in and notifications), TV/movie details and requests."""
import logging
import time
import urllib.parse

from . import config, net

log = logging.getLogger("seerr")

ADMIN = 2  # Seerr permission bit
_users = {"at": 0, "list": []}


def api(method, path, data=None):
    return net.request(method, config.SEERR_URL + "/api/v1" + path, data=data,
                       headers={"X-Api-Key": config.SEERR_API_KEY})


def users(force=False):
    if force or time.time() - _users["at"] > 300:
        out, skip = [], 0
        while True:
            d = api("GET", f"/user?take=100&skip={skip}")
            out += d.get("results", [])
            skip += 100
            if skip >= d.get("pageInfo", {}).get("results", 0):
                break
        _users.update(at=time.time(), list=out)
    return _users["list"]


def by_plex_id(plex_id):
    for force in (False, True):  # refresh once in case they were just imported
        for u in users(force):
            if u.get("plexId") and str(u["plexId"]) == str(plex_id):
                return u
    return None


def by_id(seerr_id):
    for u in users():
        if u["id"] == seerr_id:
            return u
    return None


def is_admin(u):
    return bool((u.get("permissions") or 0) & ADMIN)


def display_name(u):
    return u.get("displayName") or u.get("plexUsername") or u.get("username") or u.get("email") or f"user {u['id']}"


def contact(seerr_id):
    """(discord_id, email) for notifications. Discord only if they've linked it in Seerr."""
    u = by_id(seerr_id) or {}
    discord = None
    try:
        s = api("GET", f"/user/{seerr_id}/settings/notifications")
        ids = s.get("discordIds") or ([s["discordId"]] if s.get("discordId") else [])
        discord = next((str(i) for i in ids if i), None)
    except Exception as e:
        log.info("no notification settings for %s: %s", seerr_id, e)
    return discord, u.get("email")


def tv(tmdb_id):
    return api("GET", f"/tv/{tmdb_id}")


def movie(tmdb_id):
    return api("GET", f"/movie/{tmdb_id}")


def search_tv(title):
    d = api("GET", "/search?query=" + urllib.parse.quote(title) + "&page=1")
    return [r for r in d.get("results", []) if r.get("mediaType") == "tv"]


def create_request(tmdb_id, seasons, seerr_user_id, media="tv"):
    """Request a TV show (or movie, media="movie") on the user's behalf. Seerr applies that
    user's permissions (auto-approve or waits for an admin) and quotas."""
    body = {"mediaType": media, "mediaId": int(tmdb_id), "userId": int(seerr_user_id)}
    if media == "tv":
        body["seasons"] = seasons
    return api("POST", "/request", body)
