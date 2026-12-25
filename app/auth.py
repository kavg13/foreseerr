"""Sign in with Plex (the same PIN flow Seerr uses), limited to Seerr users."""
import hashlib
import logging
import secrets
import urllib.parse

from . import config, db, net, seerr

log = logging.getLogger("auth")

PLEX = "https://plex.tv/api/v2"
COOKIE = "fs_session"
PIN_COOKIE = "fs_pin"


def client_id():
    cid = db.kv_get("plex_client_id")
    if not cid:
        cid = "foreseerr-" + secrets.token_hex(12)
        db.kv_set("plex_client_id", cid)
    return cid


def _plex_headers(token=None):
    h = {"X-Plex-Product": config.APP_NAME, "X-Plex-Client-Identifier": client_id(),
         "X-Plex-Device-Name": config.APP_NAME, "X-Plex-Version": "1.0"}
    if token:
        h["X-Plex-Token"] = token
    return h


def start(return_base):
    """Create a Plex PIN. Returns (pin_id, url to send the browser to)."""
    pin = net.request("POST", f"{PLEX}/pins?strong=true", data={}, headers=_plex_headers())
    forward = f"{return_base}/auth/callback"
    params = {
        "clientID": client_id(), "code": pin["code"], "forwardUrl": forward,
        "context[device][product]": config.APP_NAME,
    }
    return str(pin["id"]), "https://app.plex.tv/auth#?" + urllib.parse.urlencode(params)


def finish(pin_id):
    """Exchange a completed PIN for the Plex account, then find the matching Seerr user.
    Returns (seerr_user, plex_user) or raises PermissionError with a reason for the person."""
    pin = net.get(f"{PLEX}/pins/{urllib.parse.quote(pin_id)}", headers=_plex_headers())
    token = pin.get("authToken")
    if not token:
        raise PermissionError("Plex sign-in wasn't completed. Please try again.")
    plex_user = net.get(f"{PLEX}/user", headers=_plex_headers(token))
    u = seerr.by_plex_id(plex_user["id"])
    if not u:
        log.info("Sign-in refused for Plex user %s (not a Seerr user)", plex_user.get("username"))
        raise PermissionError(
            "Your Plex account isn't set up for requests yet. Sign in to Seerr once "
            f"(or ask {config.ADMIN_NAME} to import you), then try again.")
    return u, plex_user


def new_session(u, plex_user):
    token = secrets.token_urlsafe(32)
    db.session_put(_hash(token), u["id"], seerr.display_name(u),
                   plex_user.get("thumb") or u.get("avatar"), seerr.is_admin(u),
                   config.SESSION_DAYS * 86400)
    log.info("Signed in: %s (Seerr %s, admin=%s)", seerr.display_name(u), u["id"], seerr.is_admin(u))
    return token


def session(token):
    return db.session_get(_hash(token)) if token else None


def end(token):
    if token:
        db.session_delete(_hash(token))


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()
