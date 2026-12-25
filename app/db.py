"""SQLite storage for watched shows.

Status flow:
  new      -> eligible for a Discord DM (popular enough)
  backlog  -> found on the very first run; web page only (avoids a flood of DMs)
  quiet    -> below the DM threshold; only on the web page
  pending  -> DM sent, waiting for a reaction
  undecided-> a decision was undone; waiting for a decision on the web page (no DM)
  approved -> wanted; waiting for TheTVDB (shows) or TMDB (anime movies) to list it
  listed   -> matched and served on the Sonarr / Radarr custom list
  added    -> Sonarr / Radarr has it
  covered  -> Sonarr / Radarr already had it (or its parent show) when we found it
  skipped  -> declined
  expired  -> approved, but aired long ago without ever being listed on TheTVDB
  cancelled-> the show was cancelled before airing (AniList/TMDB)
"""
import json
import sqlite3
import threading
import time

from . import config

_lock = threading.RLock()
_conn = None

FINAL = ("added", "covered", "skipped", "expired", "cancelled")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  key TEXT PRIMARY KEY,          -- 'anilist:123' or 'tmdb:456'
  kind TEXT NOT NULL,            -- 'anime', 'tv' or 'movie'
  title TEXT NOT NULL,
  alt_titles TEXT NOT NULL DEFAULT '[]',
  start_date TEXT,               -- 'YYYY-MM-DD', 'YYYY-MM', 'YYYY' or NULL
  popularity REAL DEFAULT 0,
  info TEXT NOT NULL DEFAULT '{}',   -- genres, studio/network, url, image, overview, relations
  tvdb_id INTEGER,
  tmdb_id INTEGER,               -- movies: the TMDB movie id Radarr adds by
  status TEXT NOT NULL,
  reason TEXT,
  prev_status TEXT,              -- status before the last approve/skip, for undo
  listed_at REAL,                -- when it went on the Sonarr list (drip-feed order)
  dm_channel TEXT,
  dm_message TEXT,
  first_seen REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS items_status ON items(status);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);

-- signed-in browsers (token stored hashed)
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  seerr_id INTEGER NOT NULL,
  name TEXT, avatar TEXT, is_admin INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, expires REAL NOT NULL
);

-- friends' requests for announced shows
--   held      -> waiting for TMDB/TheTVDB to list it (or the wanted season)
--   filed     -> a Seerr request was created under the user's account
--   onitsway  -> already requested/available in Seerr or Sonarr when we tried
--   failed    -> Seerr refused (message says why)
--   cancelled -> withdrawn by the user before filing
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_key TEXT NOT NULL,
  seerr_id INTEGER NOT NULL,
  user_name TEXT,
  status TEXT NOT NULL,
  seerr_request_id INTEGER,
  message TEXT,
  created REAL NOT NULL,
  updated REAL NOT NULL,
  UNIQUE(item_key, seerr_id)
);
CREATE INDEX IF NOT EXISTS requests_status ON requests(status);
"""


def conn():
    global _conn
    with _lock:
        if _conn is None:
            _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
            cols = {r[1] for r in _conn.execute("PRAGMA table_info(items)")}
            if "prev_status" not in cols:
                _conn.execute("ALTER TABLE items ADD COLUMN prev_status TEXT")
            if "tmdb_id" not in cols:
                _conn.execute("ALTER TABLE items ADD COLUMN tmdb_id INTEGER")
            if "listed_at" not in cols:
                _conn.execute("ALTER TABLE items ADD COLUMN listed_at REAL")
            _conn.commit()
        return _conn


def get(key):
    with _lock:
        r = conn().execute("SELECT * FROM items WHERE key=?", (key,)).fetchone()
        return _row(r) if r else None


def _row(r):
    d = dict(r)
    d["alt_titles"] = json.loads(d["alt_titles"] or "[]")
    d["info"] = json.loads(d["info"] or "{}")
    return d


def upsert_seen(key, kind, title, alt_titles, start_date, popularity, info, tvdb_id, status, tmdb_id=None):
    """Insert a newly found show, or refresh its details if we already know it.
    Never changes the status of a known show."""
    now = time.time()
    with _lock:
        c = conn()
        old = c.execute("SELECT key, tvdb_id FROM items WHERE key=?", (key,)).fetchone()
        if old:
            c.execute(
                "UPDATE items SET title=?, alt_titles=?, start_date=?, popularity=?, info=?, "
                "tvdb_id=COALESCE(tvdb_id, ?), tmdb_id=COALESCE(tmdb_id, ?), updated=? WHERE key=?",
                (title, json.dumps(alt_titles), start_date, popularity, json.dumps(info),
                 tvdb_id, tmdb_id, now, key),
            )
            c.commit()
            return False
        c.execute(
            "INSERT INTO items (key, kind, title, alt_titles, start_date, popularity, info, "
            "tvdb_id, tmdb_id, status, first_seen, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (key, kind, title, json.dumps(alt_titles), start_date, popularity,
             json.dumps(info), tvdb_id, tmdb_id, status, now, now),
        )
        c.commit()
        return True


def set_fields(key, **fields):
    if not fields:
        return
    fields["updated"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    with _lock:
        conn().execute(f"UPDATE items SET {cols} WHERE key=?", (*fields.values(), key))
        conn().commit()


def by_status(*statuses, order="popularity DESC"):
    q = "SELECT * FROM items"
    args = ()
    if statuses:
        q += f" WHERE status IN ({','.join('?' * len(statuses))})"
        args = statuses
    q += f" ORDER BY {order}"
    with _lock:
        return [_row(r) for r in conn().execute(q, args).fetchall()]


def counts():
    with _lock:
        return dict(conn().execute("SELECT status, COUNT(*) FROM items GROUP BY status").fetchall())


def kv_get(k, default=None):
    with _lock:
        r = conn().execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r[0] if r else default


def kv_set(k, v):
    with _lock:
        conn().execute("INSERT INTO kv(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                       (k, str(v)))
        conn().commit()


# ---------------------------------------------------------------- sessions

def session_put(token_hash, seerr_id, name, avatar, is_admin, ttl):
    now = time.time()
    with _lock:
        conn().execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?,?)",
                       (token_hash, seerr_id, name, avatar, int(bool(is_admin)), now, now + ttl))
        conn().execute("DELETE FROM sessions WHERE expires < ?", (now,))
        conn().commit()


def session_get(token_hash):
    with _lock:
        r = conn().execute("SELECT * FROM sessions WHERE token_hash=? AND expires>?",
                           (token_hash, time.time())).fetchone()
        return dict(r) if r else None


def session_delete(token_hash):
    with _lock:
        conn().execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
        conn().commit()


# ---------------------------------------------------------------- requests

def request_get(item_key, seerr_id):
    with _lock:
        r = conn().execute("SELECT * FROM requests WHERE item_key=? AND seerr_id=?",
                           (item_key, seerr_id)).fetchone()
        return dict(r) if r else None


def request_put(item_key, seerr_id, user_name, status, message=None):
    """Create or re-open a request. Returns the row."""
    now = time.time()
    with _lock:
        c = conn()
        c.execute("INSERT INTO requests (item_key, seerr_id, user_name, status, message, created, updated) "
                  "VALUES (?,?,?,?,?,?,?) ON CONFLICT(item_key, seerr_id) DO UPDATE SET "
                  "status=excluded.status, message=excluded.message, updated=excluded.updated, "
                  "user_name=excluded.user_name",
                  (item_key, seerr_id, user_name, status, message, now, now))
        c.commit()
    return request_get(item_key, seerr_id)


def request_set(req_id, **fields):
    fields["updated"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    with _lock:
        conn().execute(f"UPDATE requests SET {cols} WHERE id=?", (*fields.values(), req_id))
        conn().commit()


def requests_where(status=None, item_key=None, seerr_id=None):
    q, args = "SELECT * FROM requests WHERE 1=1", []
    for col, val in (("status", status), ("item_key", item_key), ("seerr_id", seerr_id)):
        if val is not None:
            q += f" AND {col}=?"
            args.append(val)
    with _lock:
        return [dict(r) for r in conn().execute(q + " ORDER BY created", args).fetchall()]
