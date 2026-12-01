"""Fetch + normalize items from direct RSS and Google News RSS. Tolerant of dead feeds."""
import calendar
import re
import threading
import time
import urllib.parse
import feedparser
import requests

from net import safe_get, sanitize_http_url

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0 NewsRoomBot/1.0"}
TIMEOUT = (5, 15)
MAX_FEED_BYTES = 5_000_000
_GNEWS_SEM = threading.Semaphore(2)
_SESSION = requests.Session()

# Generic promo / non-story / affiliate / betting entries that pollute feeds
PROMO_PATTERNS = (
    "bbc news app", "tech life", "newscast", "follow us",
    "sign up for", "newsletter", "live blog setup",
    "news template", "template page",
    "cyber monday", "black friday", "save nearly", "down to just",
    "how to watch", "live stream", "predictions:", "betting tips", "super 6",
    "over 2.5", "btts", "both teams to score", "clean sheets", "goals stats",
)
_DEAL_RE = re.compile(
    r"(?:\bsave\s+(?:up\s+to\s+|nearly\s+)?(?:\d+%|[$£€]\d+)|\b\d+%\s+off\b)",
    re.I,
)

# High-precision non-English marker words (Somali / Luganda) seen in regional GNews queries
_NON_ENGLISH_WORDS = {
    "oo", "ka", "ku", "mu", "dhacay", "soomaaliya", "beenisay", "askar",
    "egamba", "bannyonyodde", "obulwadde", "abakungubazi", "omukyala",
    "poliisi", "abaana", "ebikwata", "manya", "okuyingiza", "bwe",
}


def _is_promo(title, link, summary=""):
    t = (title or "").strip().lower()
    if len(t) < 15:
        return True
    if _DEAL_RE.search(t):
        return True
    s = (summary or "").lower()
    if any(p in t or p in s for p in ("cyber monday", "black friday")):
        return True
    if "amazon" in s and any(w in t or w in s for w in ("discount", "deal", "save ")):
        return True
    return any(p in t for p in PROMO_PATTERNS)


def _is_non_english(title):
    words = re.findall(r"[a-z]+", (title or "").lower())
    hits = sum(1 for w in words if w in _NON_ENGLISH_WORDS)
    return hits >= 2


def normalize_outlet(outlet, fallback=""):
    """Domains ('telegraph.co.uk') -> display names ('Telegraph'), and drop SEO tails."""
    outlet = (outlet or fallback or "").strip()
    if re.match(r"^[\w-]+\.[\w.]+$", outlet or ""):
        outlet = outlet.split(".")[0].replace("-", " ").title()
    elif len(outlet) > 28 and (" - " in outlet or " | " in outlet):
        outlet = re.split(r"\s+[-|｜]\s+", outlet, maxsplit=1)[0].strip()
    return outlet or fallback or "?"


def clean_title(title, outlet):
    """Drop trailing tails (we render the outlet separately):
    ' - Outlet Name', ' - outlet.domain' and ' | Outlet ...' alike."""
    title = (title or "").strip()
    if outlet and outlet.lower() not in ("google news", "?"):
        title = re.sub(r"\s+[–—-]\s*" + re.escape(outlet) + r"\s*$",
                       "", title, flags=re.IGNORECASE).strip()
        title = re.sub(r"\s+[|｜]\s*" + re.escape(outlet.split()[0]) + r".*$",
                       "", title, flags=re.IGNORECASE).strip()
    title = re.sub(r"\s+[–—-]\s*[\w-]+\.[\w.]+\s*$", "", title).strip()
    return title


def _parse_feed(url, name, pillar, trust, is_gnews=False):
    try:
        if is_gnews:
            with _GNEWS_SEM:
                time.sleep(0.25)
                content = safe_get(_SESSION, url, headers=UA, timeout=TIMEOUT, max_bytes=MAX_FEED_BYTES)
        else:
            content = safe_get(_SESSION, url, headers=UA, timeout=TIMEOUT, max_bytes=MAX_FEED_BYTES)
        fp = feedparser.parse(content)
        items = []
        for e in (fp.entries or [])[:30]:
            raw_link = (getattr(e, "link", "") or "").strip()
            link = sanitize_http_url(raw_link)
            title = (getattr(e, "title", "") or "").strip()
            if not link or not title:
                continue
            summary = (getattr(e, "summary", "") or getattr(e, "description", "") or "")[:500]
            if _is_promo(title, link, summary):
                continue
            if is_gnews and _is_non_english(title):
                continue
            published = getattr(e, "published", "") or getattr(e, "updated", "")
            published_parsed = getattr(e, "published_parsed", None) or getattr(e, "updated_parsed", None)
            ts = float(calendar.timegm(published_parsed)) if published_parsed else time.time()
            # feedparser may expose media thumbnail
            image = ""
            try:
                media = getattr(e, "media_thumbnail", None) or getattr(e, "media_content", None)
                if media and isinstance(media, list) and media[0].get("url"):
                    image = sanitize_http_url(media[0]["url"]) or ""
            except Exception:
                pass
            # Google News RSS carries the real outlet in <source>; prefer it over feed name.
            raw_outlet = name
            try:
                src = e.get("source") if isinstance(e, dict) else getattr(e, "source", None)
                if isinstance(src, dict) and src.get("title"):
                    raw_outlet = src["title"].strip()
                elif isinstance(src, str) and src.strip():
                    raw_outlet = src.strip()
            except Exception:
                pass
            outlet = normalize_outlet(raw_outlet, name)
            title = clean_title(title, outlet)
            items.append({
                "title": title, "link": link, "summary": summary,
                "published": published, "ts": ts, "image": image,
                "source": name, "outlet": outlet, "pillar": pillar, "trust": trust,
            })
        return items, None
    except Exception as ex:
        return [], f"{name}: {ex}"


def gnews_url(query):
    q = urllib.parse.quote(f"{query} when:6h")
    return f"https://news.google.com/rss/search?q={q}&hl=en-UG&gl=UG&ceid=UG:en"


def collect(sources):
    from concurrent.futures import ThreadPoolExecutor
    jobs = []
    for s in sources.get("direct_rss", []):
        jobs.append(("direct", s["url"], s["name"], s["pillar"], s.get("trust", 3)))
    for g in sources.get("gnews_queries", []):
        jobs.append(("gnews", gnews_url(g["query"]), g["name"], g["pillar"], g.get("trust", 3)))

    def _one(job):
        kind, url, name, pillar, trust = job
        items, err = _parse_feed(url, name, pillar, trust, is_gnews=(kind == "gnews"))
        if kind == "gnews":
            for it in items:
                it["via"] = "Google News"
        return items, err

    all_items, errors = [], []
    with ThreadPoolExecutor(max_workers=12) as ex:
        for items, err in ex.map(_one, jobs):
            all_items += items
            if err:
                errors.append(err)
    # newest first
    all_items.sort(key=lambda x: x.get("ts", 0), reverse=True)
    return all_items, errors
