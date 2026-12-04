"""Small shared helpers: JSON I/O, identity keys for dedupe, dates, logging, text."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import signal
import tempfile
import threading
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")

log = logging.getLogger("pipeline")


def setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("urllib3", "httpx", "httpcore", "anthropic", "trafilatura", "charset_normalizer", "pypdf"):
        logging.getLogger(noisy).setLevel(logging.ERROR if noisy == "pypdf" else logging.WARNING)


@contextmanager
def time_limit(seconds: float, what: str = "operation"):
    """Raise TimeoutError if the block runs longer than `seconds`: a guard for pure-Python work that can spin
    on odd input (PDF parsing). Needs SIGALRM, so it only applies in the main thread on POSIX."""
    if seconds <= 0 or not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def _expired(signum, frame):
        raise TimeoutError(f"{what} took longer than {seconds:g}s")

    previous = signal.signal(signal.SIGALRM, _expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


# --------------------------------------------------------------------------- JSON I/O

def read_json(path: Path, default: Any = None) -> Any:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except json.JSONDecodeError as e:
        log.error("Corrupt JSON in %s: %s", path, e)
        if default is not None:
            return default
        raise


def dumps(obj: Any, compact: bool = False) -> str:
    if compact:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def write_json(path: Path, obj: Any, compact: bool = False) -> str:
    text = dumps(obj, compact=compact)
    write_text_atomic(path, text)
    return text


def sha(text: str | bytes, n: int = 12) -> str:
    if isinstance(text, str):
        text = text.encode("utf-8")
    return hashlib.sha1(text).hexdigest()[:n]


# --------------------------------------------------------------------------- time

def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso_utc(t: dt.datetime | None = None) -> str:
    return (t or now_utc()).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_et() -> dt.date:
    return now_utc().astimezone(ET).date()


def parse_date(value: Any) -> dt.date | None:
    """Best-effort date parsing for API/feed values. Returns None when unknown."""
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (list, tuple)):  # Crossref date-parts or time.struct_time
        try:
            parts = list(value)[:3]
            if len(parts) >= 3 and all(isinstance(p, int) for p in parts[:3]) and parts[0] > 1000:
                return dt.date(parts[0], parts[1] or 1, parts[2] or 1)
            if len(parts) == 2:
                return dt.date(parts[0], parts[1] or 1, 1)
            if len(parts) == 1:
                return dt.date(parts[0], 1, 1)
        except (TypeError, ValueError):
            return None
    s = str(value).strip()
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    try:
        from dateutil import parser as dparser

        return dparser.parse(s, fuzzy=True).date()
    except Exception:
        m = re.search(r"\b(19|20)\d{2}\b", s)
        return dt.date(int(m[0]), 1, 1) if m else None


# --------------------------------------------------------------------------- identity keys

def norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip().lower()
    d = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", d)
    d = re.sub(r"^doi:\s*", "", d)
    return d or None


def norm_arxiv(aid: str | None) -> str | None:
    if not aid:
        return None
    a = aid.strip()
    a = re.sub(r"^(https?://)?(www\.)?(arxiv\.org|export\.arxiv\.org)/(abs|pdf|html)/", "", a, flags=re.I)
    a = re.sub(r"^arxiv:", "", a, flags=re.I)
    a = re.sub(r"\.pdf$", "", a)
    a = re.sub(r"v\d+$", "", a)
    return a.lower() or None


def arxiv_from_doi(doi: str | None) -> str | None:
    d = norm_doi(doi)
    if d and d.startswith("10.48550/arxiv."):
        return d.split("10.48550/arxiv.", 1)[1]
    return None


_TRACKING = re.compile(r"^(utm_|ref$|source$|fbclid$|gclid$|mc_)", re.I)


def norm_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        p = urlsplit(url.strip())
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+$", "", p.path or "")
    path = re.sub(r"/index\.html?$", "", path)
    q = "&".join(sorted(kv for kv in (p.query or "").split("&") if kv and not _TRACKING.match(kv.split("=")[0])))
    return f"{host}{path}" + (f"?{q}" if q else "")


def title_key(title: str | None) -> str | None:
    if not title:
        return None
    t = unicodedata.normalize("NFKD", title).lower()
    t = re.sub(r"[^a-z0-9一-鿿]+", "", t)
    if len(t) < 12:
        return None
    return "t:" + sha(t[:120], 16)


def identity_keys(*, doi: str | None = None, arxiv_id: str | None = None, openalex_id: str | None = None,
                  url: str | None = None, title: str | None = None, extra_urls: Iterable[str] = ()) -> set[str]:
    keys: set[str] = set()
    d = norm_doi(doi)
    if d:
        keys.add("doi:" + d)
        a2 = arxiv_from_doi(d)
        if a2:
            keys.add("arxiv:" + a2)
    a = norm_arxiv(arxiv_id)
    if a:
        keys.add("arxiv:" + a)
        keys.add("doi:10.48550/arxiv." + a)
    if openalex_id:
        keys.add("oa:" + openalex_id.rsplit("/", 1)[-1].upper())
    for u in [url, *extra_urls]:
        nu = norm_url(u)
        if nu:
            keys.add("url:" + nu)
            m = re.search(r"arxiv\.org/(?:abs|pdf|html)/([^?#]+)", u or "")
            if m:
                keys.add("arxiv:" + norm_arxiv(m[1]))
            m = re.search(r"doi\.org/(10\.[^?#]+)", u or "")
            if m:
                keys.add("doi:" + norm_doi(m[1]))
    tk = title_key(title)
    if tk:
        keys.add(tk)
    return keys


# --------------------------------------------------------------------------- text

def clean_ws(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def strip_tags(html: str | None) -> str:
    if not html:
        return ""
    try:
        from bs4 import BeautifulSoup

        return clean_ws(BeautifulSoup(html, "lxml").get_text(" "))
    except Exception:
        return clean_ws(re.sub(r"<[^>]+>", " ", html))


def truncate(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def slugify(text: str, n: int = 40) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t[:n].rstrip("-") or "item"
