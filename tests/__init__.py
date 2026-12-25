"""Tests never touch the network: anything a test doesn't mock fails fast as an HTTP error."""
from app import net


def _offline(method, url, **kw):
    raise net.HTTPError(599, f"network disabled in tests ({method} {url.split('?')[0]})")


net.request = _offline
