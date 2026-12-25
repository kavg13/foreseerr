"""Tiny JSON-over-HTTP helper (standard library only)."""
import json
import time
import urllib.error
import urllib.request

UA = "announce-watch/1.0"


class HTTPError(Exception):
    def __init__(self, status, body):
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


def request(method, url, data=None, headers=None, timeout=60, retries=3):
    hdrs = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        hdrs["Content-Type"] = "application/json"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", "replace")
            if e.code == 429 and attempt < retries:
                wait = 5.0
                try:
                    wait = float(json.loads(text).get("retry_after", wait))
                except Exception:
                    wait = float(e.headers.get("Retry-After", wait) or wait)
                time.sleep(min(wait, 120) + 0.5)
                continue
            if e.code >= 500 and attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            raise HTTPError(e.code, text)
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries:
                time.sleep(3 * (attempt + 1))
                continue
            raise


def get(url, **kw):
    return request("GET", url, **kw)
