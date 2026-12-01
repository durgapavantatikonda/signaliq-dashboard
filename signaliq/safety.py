"""URL safety checks for anything that makes the server fetch a URL.

SignalIQ fetches URLs on behalf of whoever is using the dashboard (page
captures, request replay, creative downloads). Without these checks a visitor
could point it at file:// paths, localhost services, or cloud metadata
endpoints on the server's private network. Every outbound fetch goes through
`check_public_url` first, and redirects are re-checked hop by hop.

Set SIGNALIQ_ALLOW_PRIVATE=1 only for local testing against a private host.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import urllib.error
import urllib.parse
import urllib.request


class UnsafeURL(ValueError):
    """Raised when a URL must not be fetched."""


def _allow_private() -> bool:
    return os.environ.get("SIGNALIQ_ALLOW_PRIVATE", "") == "1"


def check_public_url(url: str) -> None:
    """Raise UnsafeURL unless url is plain http(s) to a public address."""
    try:
        u = urllib.parse.urlsplit(url or "")
    except ValueError as exc:
        raise UnsafeURL(f"Malformed URL: {exc}") from exc
    if u.scheme not in ("http", "https") or not u.hostname:
        raise UnsafeURL("Only http(s) URLs with a host can be fetched.")
    if _allow_private():
        return
    port = u.port or (443 if u.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(u.hostname, port, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise UnsafeURL(f"Could not resolve host '{u.hostname}'.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            raise UnsafeURL("That address is private or internal, so it can't be fetched.")


class _NoAutoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_public(url: str, *, method: str = "GET", headers: dict | None = None,
                 data: bytes | None = None, timeout: float = 15.0, max_redirects: int = 4):
    """Open url with urllib, checking every hop. Returns the response object.

    HTTPError responses are returned as-is (status codes are useful data), so
    callers can read e.code and e.read() from them.
    """
    opener = urllib.request.build_opener(_NoAutoRedirect)
    current = url
    for _ in range(max_redirects + 1):
        check_public_url(current)
        req = urllib.request.Request(current, method=method, headers=headers or {}, data=data)
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") if e.headers else None
            if e.code in (301, 302, 303, 307, 308) and loc:
                current = urllib.parse.urljoin(current, loc)
                method = "GET" if e.code in (301, 302, 303) else method
                data = None if method == "GET" else data
                continue
            return e
    raise UnsafeURL("Too many redirects.")
