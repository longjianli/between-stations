"""HTTP helpers: one session with retries, per-host politeness delays and size caps.

Every network failure surfaces as FetchError so callers can degrade gracefully per source.
"""
from __future__ import annotations

import threading
import time
from typing import Any
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config
from .util import log


class FetchError(Exception):
    pass


_session: requests.Session | None = None
_lock = threading.Lock()
_last_hit: dict[str, float] = {}
_blocked: dict[str, float] = {}      # host -> when its "come back later" (429 + long Retry-After) runs out
MAX_BYTES = 12 * 1024 * 1024


def session() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        # 429 is handled in get(), not here: urllib3 would sleep for whatever Retry-After a server sends, and a
        # rate-limited API can say "come back in 8 hours" (that once held a run for an hour and a half).
        retry = Retry(total=3, connect=3, read=2, status=3, backoff_factor=1.5,
                      status_forcelist=(500, 502, 503, 504), allowed_methods=("GET", "HEAD"),
                      respect_retry_after_header=False, raise_on_status=False)
        adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=16)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _session = s
    return _session


def _throttle(url: str) -> None:
    host = (urlsplit(url).hostname or "").lower()
    gap = config.HOST_MIN_INTERVAL.get(host, 0.3)
    with _lock:
        wait = _last_hit.get(host, 0.0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_hit[host] = time.monotonic()


def _retry_after(r: requests.Response) -> float | None:
    value = r.headers.get("Retry-After")
    try:
        return max(0.0, Retry().parse_retry_after(value)) if value else None
    except Exception:
        return None


def get(url: str, *, params: dict | None = None, headers: dict | None = None, api: bool = False,
        timeout: float | None = None, accept: str | None = None, max_bytes: int = MAX_BYTES) -> requests.Response:
    """GET with size and time caps. On 429 it waits a short Retry-After and tries again; a host that asks
    for a longer pause is skipped for the rest of the run (its sources fail fast, the others go on)."""
    h = {"User-Agent": config.USER_AGENT_API if api else config.USER_AGENT_FEEDS,
         "Accept": accept or ("application/json" if api else
                              "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/html;q=0.8, */*;q=0.5"),
         "Accept-Language": "en-US,en;q=0.8"}
    if headers:
        h.update(headers)
    host = (urlsplit(url).hostname or "").lower()
    for attempt in range(3):
        later = _blocked.get(host, 0.0) - time.monotonic()
        if later > 0:
            raise FetchError(f"rate-limited: {host} asked us to come back in {later / 60:.0f} min; skipped this run")
        r = _fetch(url, params, h, timeout, max_bytes)
        if r.status_code != 429:
            break
        wait = _retry_after(r)
        if wait is not None and wait > config.HTTP_MAX_RETRY_AFTER:
            _blocked[host] = time.monotonic() + wait
            log.warning("%s is rate-limiting us (Retry-After %.0f min): skipping it for the rest of this run",
                        host, wait / 60)
            raise FetchError(f"rate-limited: {host} asked us to come back in {wait / 60:.0f} min; skipped this run")
        if attempt == 2:
            break
        wait = 5.0 * (attempt + 1) if wait is None else wait
        log.info("%s: HTTP 429, waiting %.0fs", host, wait)
        time.sleep(wait)
    if r.status_code >= 400:
        raise FetchError(f"HTTP {r.status_code} for {r.url[:160]}")
    return r


def _fetch(url: str, params: dict | None, h: dict, timeout: float | None, max_bytes: int) -> requests.Response:
    _throttle(url)
    started = time.monotonic()
    try:
        r = session().get(url, params=params, headers=h, timeout=timeout or config.HTTP_TIMEOUT, stream=True,
                          allow_redirects=True)
    except requests.RequestException as e:
        raise FetchError(f"{type(e).__name__}: {str(e)[:200]}") from e
    try:
        chunks, size = [], 0
        for chunk in r.iter_content(64 * 1024):
            size += len(chunk)
            if size > max_bytes:
                raise FetchError(f"response larger than {max_bytes} bytes: {url}")
            if time.monotonic() - started > config.HTTP_MAX_SECONDS:     # a server trickling bytes forever
                raise FetchError(f"download took over {config.HTTP_MAX_SECONDS}s: {url[:160]}")
            chunks.append(chunk)
        r._content = b"".join(chunks)
    except requests.RequestException as e:
        raise FetchError(f"read error {type(e).__name__}: {str(e)[:200]}") from e
    finally:
        r.close()
    return r


def probe(url: str, *, accept: str | None = None, timeout: float | None = None, n: int = 2048) -> tuple[bytes, str, str]:
    """The first n bytes of a resource (content, content_type, final_url): enough to tell a PDF from a login
    page without downloading the whole file."""
    h = {"User-Agent": config.USER_AGENT_FEEDS, "Accept": accept or "*/*", "Accept-Language": "en-US,en;q=0.8"}
    host = (urlsplit(url).hostname or "").lower()
    if _blocked.get(host, 0.0) > time.monotonic():
        raise FetchError(f"rate-limited: {host}; skipped this run")
    _throttle(url)
    try:
        r = session().get(url, headers=h, timeout=timeout or config.HTTP_TIMEOUT, stream=True, allow_redirects=True)
    except requests.RequestException as e:
        raise FetchError(f"{type(e).__name__}: {str(e)[:200]}") from e
    try:
        if r.status_code >= 400:
            raise FetchError(f"HTTP {r.status_code} for {r.url[:160]}")
        head = b""
        for chunk in r.iter_content(n):
            head += chunk
            if len(head) >= n:
                break
        return head[:n], r.headers.get("content-type", ""), r.url
    except requests.RequestException as e:
        raise FetchError(f"read error {type(e).__name__}: {str(e)[:200]}") from e
    finally:
        r.close()


def get_json(url: str, **kw: Any) -> Any:
    r = get(url, api=True, **kw)
    try:
        return r.json()
    except ValueError as e:
        # Crossref occasionally returns an empty body on the first hit; one polite retry.
        time.sleep(2)
        r = get(url, api=True, **kw)
        try:
            return r.json()
        except ValueError:
            raise FetchError(f"invalid JSON from {url[:160]}: {str(e)[:120]}") from e


def get_text(url: str, **kw: Any) -> tuple[str, str]:
    """Returns (text, final_url)."""
    r = get(url, **kw)
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding or "utf-8"
    return r.text, r.url


def get_bytes(url: str, **kw: Any) -> tuple[bytes, str, str]:
    """Returns (content, content_type, final_url)."""
    r = get(url, **kw)
    return r.content, r.headers.get("content-type", ""), r.url


def safe(label: str, fn, *args, default=None, **kwargs):
    """Run a source fetch; log and swallow any failure (one broken source never stops the run)."""
    try:
        return fn(*args, **kwargs)
    except FetchError as e:
        log.warning("[%s] fetch failed: %s", label, e)
    except Exception as e:  # parsing errors, redesigned pages, etc.
        log.warning("[%s] failed: %s: %s", label, type(e).__name__, str(e)[:300])
    return default
