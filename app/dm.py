"""Discord DMs to the admin through the bot's REST API (no gateway connection,
so it can share an existing bot's token without disturbing it).

Each new show is one DM with ✅ / ❌ reactions. Only the admin's reactions count."""
import logging
import urllib.parse

from . import config, net

log = logging.getLogger("dm")

API = "https://discord.com/api/v10"
YES, NO = "✅", "❌"
_dm_channel = None


def _api(method, path, data=None):
    return net.request(method, API + path, data=data, headers={
        "Authorization": f"Bot {config.DISCORD_TOKEN}",
        "User-Agent": f"DiscordBot ({config.SITE_URL}, 1.0) {config.APP_NAME}",
    })


def enabled():
    return bool(config.DISCORD_TOKEN and config.ADMIN_DISCORD_ID) and not config.DRY_RUN


def channel():
    global _dm_channel
    if _dm_channel is None:
        _dm_channel = _api("POST", "/users/@me/channels", {"recipient_id": config.ADMIN_DISCORD_ID})["id"]
    return _dm_channel


def _when(item):
    d = item.get("start_date")
    if not d:
        return "TBA"
    import datetime as dt
    parts = d.split("-")
    try:
        if len(parts) == 3:
            return dt.date(*map(int, parts)).strftime("%b %-d, %Y")
        if len(parts) == 2:
            return dt.date(int(parts[0]), int(parts[1]), 1).strftime("%B %Y")
    except ValueError:
        pass
    return d


def _title(item):
    try:
        from . import titles
        return titles.cached(item["key"])[0] or item["title"]
    except Exception:
        return item["title"]


def embed_for(item):
    info = item["info"]
    movie = item["kind"] == "movie"
    kind = ("Anime movie" if info.get("anime") else "Movie") if movie else \
        ("Anime" if item["kind"] == "anime" else "TV")
    alts = [a for a in item["alt_titles"] if a.isascii()][:2]
    if movie:
        from . import radarr
        tmdb = item.get("tmdb_id")
        fields = [
            {"name": "Releases", "value": _when(item), "inline": True},
            {"name": "Studio", "value": info.get("studio") or "—", "inline": True},
            {"name": "TMDB", "value": f"listed ({tmdb})" if tmdb else "not matched yet; added when it is",
             "inline": True},
        ]
        if radarr.list_for(item) == "kids":
            fields.append({"name": "Goes to", "value": "Kids movies", "inline": True})
    else:
        fields = [
            {"name": "Premieres", "value": _when(item), "inline": True},
            {"name": "Studio" if item["kind"] == "anime" else "Network",
             "value": info.get("studio") or "—", "inline": True},
            {"name": "TheTVDB", "value": f"listed ({item['tvdb_id']})" if item.get("tvdb_id")
             else "not listed yet; added when it is", "inline": True},
        ]
    if info.get("labels"):
        fields.append({"name": "Type", "value": " · ".join(l["t"] for l in info["labels"][:8]), "inline": False})
    if info.get("genres"):
        fields.append({"name": "Genres", "value": ", ".join(info["genres"][:5]), "inline": False})
    e = {
        "title": f"New {kind}: {_title(item)}"[:256],
        "url": info.get("url"),
        "description": ((" / ".join(alts) + "\n\n") if alts else "") + (info.get("overview") or ""),
        "color": 0xF59E0B if movie else (0x5865F2 if item["kind"] == "anime" else 0x2ECC71),
        "fields": fields,
        "footer": {"icon_url": f"{config.SITE_URL}/static/icon-64.png",
                   "text": f"{config.APP_NAME}  ·  {YES} add to {'Radarr' if movie else 'Sonarr'}   {NO} skip   ·   popularity {item['popularity']:.0f}"},
    }
    if info.get("image"):
        e["thumbnail"] = {"url": info["image"]}
    return e


def post_item(item):
    """Send the approval DM. Returns (channel_id, message_id)."""
    ch = channel()
    msg = _api("POST", f"/channels/{ch}/messages", {"embeds": [embed_for(item)]})
    for emoji in (YES, NO):
        _api("PUT", f"/channels/{ch}/messages/{msg['id']}/reactions/{urllib.parse.quote(emoji)}/@me")
    return ch, msg["id"]


def decision(ch, mid):
    """'yes', 'no' or None, based on the admin's reactions."""
    for emoji, verdict in ((YES, "yes"), (NO, "no")):
        users = _api("GET", f"/channels/{ch}/messages/{mid}/reactions/{urllib.parse.quote(emoji)}?limit=100")
        if any(u["id"] == config.ADMIN_DISCORD_ID for u in users or []):
            return verdict
    return None


def note(text, reply_to=None):
    if not enabled():
        log.info("[dm] %s", text)
        return
    body = {"content": text[:1900]}
    if reply_to:
        body["message_reference"] = {"message_id": reply_to, "fail_if_not_exists": False}
    _api("POST", f"/channels/{channel()}/messages", body)


def send_user(discord_id, content=None, embed=None):
    """DM any Discord user (the bot must share a server with them)."""
    ch = _api("POST", "/users/@me/channels", {"recipient_id": str(discord_id)})["id"]
    body = {}
    if content:
        body["content"] = content[:1900]
    if embed:
        body["embeds"] = [embed]
    _api("POST", f"/channels/{ch}/messages", body)
