"""Settings, all from environment variables (see README.md)."""
import os


def _get(name, default=""):
    return os.environ.get(name, default).strip()


def _int(name, default):
    try:
        return int(_get(name, str(default)))
    except ValueError:
        return default


def _float(name, default):
    try:
        return float(_get(name, str(default)))
    except ValueError:
        return default


def _list(name, default):
    return [x.strip() for x in _get(name, default).split(",") if x.strip()]


DB_PATH = _get("DB_PATH", "/data/watch.db")
WEB_PORT = _int("WEB_PORT", 8790)
APP_NAME = _get("APP_NAME", "Foreseerr")
# Address Sonarr/Radarr use to reach this app's lists (usually a LAN address).
PUBLIC_URL = _get("PUBLIC_URL", "http://localhost:8790").rstrip("/")
# Address people open in their browser (e.g. behind a reverse proxy); used in messages and sign-in.
SITE_URL = _get("SITE_URL", "http://localhost:8790").rstrip("/")
# Host names the sign-in may return to (host[:port], comma-separated).
ALLOWED_HOSTS = _list("ALLOWED_HOSTS", "localhost:8790")
# Secret query key Sonarr/Radarr must send to read the lists. Required: without it the lists
# aren't served at all.
LIST_KEY = _get("LIST_KEY")
# What users are told to contact ("ask <ADMIN_NAME> to approve it").
ADMIN_NAME = _get("ADMIN_NAME", "the admin")
# Name of the Discord bot that messages people (shown in messages and on the page). Optional.
BOT_NAME = _get("BOT_NAME")


def ready_note():
    """Last line of a 'request filed' message."""
    if BOT_NAME:
        return f"You'll get the usual {BOT_NAME} message when it's ready to watch."
    return "You'll be notified when it's ready to watch."
SESSION_DAYS = _int("SESSION_DAYS", 30)

SMTP_HOST = _get("SMTP_HOST")
SMTP_PORT = _int("SMTP_PORT", 587)
SMTP_LOGIN = _get("SMTP_LOGIN")
SMTP_PASSWORD = _get("SMTP_PASSWORD")
SMTP_FROM = _get("SMTP_FROM")

SONARR_URL = _get("SONARR_URL", "http://localhost:8989").rstrip("/")
SONARR_API_KEY = _get("SONARR_API_KEY")
RADARR_URL = _get("RADARR_URL", "http://localhost:7878").rstrip("/")
RADARR_API_KEY = _get("RADARR_API_KEY")
SEERR_URL = _get("SEERR_URL", "http://localhost:5055").rstrip("/")
SEERR_API_KEY = _get("SEERR_API_KEY") or _get("OVERSEERR_API_KEY")
# Sonarr import lists. Empty root = Sonarr's first root folder.
SONARR_ANIME_ROOT = _get("SONARR_ANIME_ROOT")
SONARR_TV_ROOT = _get("SONARR_TV_ROOT")
SONARR_PROFILE = _int("SONARR_PROFILE", 1)
SONARR_ANIME_TAG = _get("SONARR_ANIME_TAG", "anime")  # tag label for anime (created if missing); empty = none

DISCORD_TOKEN = _get("DISCORD_TOKEN")
ADMIN_DISCORD_ID = _get("ADMIN_DISCORD_ID")

# Schedules (minutes)
TICK_MINUTES = _int("TICK_MINUTES", 5)
SCRAPE_EVERY_MIN = _int("SCRAPE_EVERY_MIN", 720)
MATCH_EVERY_MIN = _int("MATCH_EVERY_MIN", 180)
MAPPING_EVERY_MIN = _int("MAPPING_EVERY_MIN", 1440)

# What gets a Discord DM (everything else is still listed on the web page)
ANIME_MIN_POPULARITY_DM = _int("ANIME_MIN_POPULARITY_DM", 3000)
TV_MIN_POPULARITY = _float("TV_MIN_POPULARITY", 3.0)
TV_LANGUAGES = _list("TV_LANGUAGES", "en")
TV_EXCLUDE_GENRES = _list("TV_EXCLUDE_GENRES", "Talk,News,Soap")
TV_MAX_PAGES = _int("TV_MAX_PAGES", 15)
ANIME_FORMATS = _list("ANIME_FORMATS", "TV,TV_SHORT,ONA")
# Movies (TMDB through Seerr, plus anime movies from AniList)
MOVIES = _get("MOVIES", "true").lower() in ("1", "true", "yes")
MOVIE_MIN_POPULARITY = _float("MOVIE_MIN_POPULARITY", 3.0)       # listed on the page at all
MOVIE_MIN_POPULARITY_DM = _float("MOVIE_MIN_POPULARITY_DM", 4.0)  # gets a Discord DM
MOVIE_EXCLUDE_GENRES = _list("MOVIE_EXCLUDE_GENRES", "Documentary,TV Movie")
MOVIE_MAX_PAGES = _int("MOVIE_MAX_PAGES", 15)
RADARR_ROOT = _get("RADARR_ROOT")  # empty = Radarr's first root folder
# Optional second list for TMDB "Family" movies (not anime). Empty = they go to the main list.
RADARR_KIDS_ROOT = _get("RADARR_KIDS_ROOT")
RADARR_PROFILE = _int("RADARR_PROFILE", 1)
RADARR_MIN_AVAILABILITY = _get("RADARR_MIN_AVAILABILITY", "inCinemas")
DMS_PER_TICK = _int("DMS_PER_TICK", 1)
# Sequels/new parts of shows already in Sonarr are approved without asking.
AUTO_APPROVE_SEQUELS = _get("AUTO_APPROVE_SEQUELS", "true").lower() in ("1", "true", "yes")

# Drip-feed: Sonarr gets at most this many new shows per list per sync, one sync every N minutes.
DRIP_BATCH = _int("DRIP_BATCH", 10)
DRIP_EVERY_MIN = _int("DRIP_EVERY_MIN", 15)

MAL_CLIENT_ID = _get("MAL_CLIENT_ID")  # optional; without it the community Jikan API is tried

TAUTULLI_URL = _get("TAUTULLI_URL", "http://localhost:8181").rstrip("/")
TAUTULLI_API_KEY = _get("TAUTULLI_API_KEY")
TASTE_MIN_MATCH = _int("TASTE_MIN_MATCH", 70)  # % shown in the "For you" tab

DRY_RUN = _get("DRY_RUN", "false").lower() in ("1", "true", "yes")
KUMA_PUSH_URL = _get("KUMA_PUSH_URL")

FRIBB_URL = _get(
    "FRIBB_URL",
    "https://raw.githubusercontent.com/Fribb/anime-lists/master/anime-list-full.json",
)
