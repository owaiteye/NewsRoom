"""V2 Telegram channel listener.

Public channels are fetched statelessly over HTTPS from https://t.me/s/<channel>
(no Telegram account login or MTProto session needed). Optional private channels
(marked `private: true` in config/sources.yaml) can still use Telethon if
API_ID, API_HASH, and TELEGRAM_SESSION_STRING are provided.
"""
import datetime
from html.parser import HTMLParser
import os
import re
import time
import urllib.parse
import requests
import yaml

from net import safe_get, sanitize_http_url

URL_RE = re.compile(r"https?://[^\s)]+")
LEAD_OUTLET_RE = re.compile(r"^([A-Z][\w&.\-]*(\s+[A-Z][\w&.\-]*)*)\s*\((.+)\)\s*$")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0 NewsRoomBot/1.0"}
_SESSION = requests.Session()


def _clean_text(text):
    """Drop raw URLs (we keep the first as the link) and unwrap 'Outlet (Headline)'.
    Also strip leading emoji/decoration prefixes source channels love
    (e.g. '🇮🇷 🪖 🇮🇷 💥 - Headline' -> 'Headline')."""
    urls = URL_RE.findall(text or "")
    text = URL_RE.sub(" ", text or "")
    text = re.sub(r"[\u200b-\u200f\u2060-\u2064\ufeff]", "", text)  # invisible chars FIRST
    text = re.sub(r"\(\s*\)", "", text)  # leftover empty parens after URL strip
    text = re.sub(r"\s+", " ", text).strip()
    # trailing "| Outlet" / "| outlet.domain" tails (we render the source separately)
    text = re.sub(r"\s+[|｜]\s*[\w. ]{2,40}$", "", text).strip()
    m = LEAD_OUTLET_RE.match(text)
    if m:
        text = m.group(3).strip().rstrip(")")
    # channel artifacts that defeat dedupe: hashtags, trailing @handle tags, "writes X" bylines
    text = re.sub(r"#\w+", "", text)
    text = re.sub(r"\s*[^\w\s()]*\s*@[A-Za-z0-9_]{3,}\s*$", "", text)
    text = re.sub(r"\s*,?\s*writes\s+[A-Z][\w.\-]*\.?\s*$", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    # strip leading non-alphanumeric decor (flags, bullets, dashes)
    text = re.sub(r"^[^A-Za-z0-9(\[]+", "", text).strip()
    text = re.sub(r"^[\(\[]+[^A-Za-z0-9(\[]*", "", text).strip()
    # orphan closing paren left by the strips above ("bank ) The..." -> "bank The...")
    io, ic = text.find("("), text.find(")")
    if ic != -1 and (io == -1 or ic < io):
        text = (text[:ic] + text[ic + 1:]).strip()
    if "(" not in text:
        text = text.rstrip(")").strip()
    return re.sub(r"\s+", " ", text).strip(), urls


def _cut_words(text, limit=260):
    text = (text or "").strip()
    # never leave a dangling opening paren at the end
    text = re.sub(r"\s*\(\s*$", "", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:—-.")
    cut = re.sub(r"\s*\(\s*$", "", cut).strip()
    return cut + "…"


# Channel ad spam (pump schemes, fake giveaways). Legit crypto news stays.
SPAM_PATTERNS = (
    "trade the inevitable", "100x", "moonshot", "moon shot", "presale live",
    "presale is live", "giveaway", "guaranteed profit", "double your money",
    "risk-free profit", "outcome's first", "join the presale",
    "if you trade cryptocurrencies", "join the group", "i strongly recommend you join",
)


def _is_spam(text):
    t = (text or "").lower()
    return any(p in t for p in SPAM_PATTERNS)


class _TGPreviewParser(HTMLParser):
    """Extract messages, timestamps, text, link-preview cards, and links from t.me/s/ HTML."""

    def __init__(self):
        super().__init__()
        self.messages = []
        self._cur = None
        self._msg_depth = 0
        self._cap_mode = None  # "text" | "lp_title" | "lp_desc"
        self._cap_depth = 0

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        cls = set((attr.get("class") or "").split())

        if tag == "div" and "tgme_widget_message" in cls and attr.get("data-post"):
            self._cur = {
                "data_post": attr["data-post"],
                "datetime": "",
                "text_parts": [],
                "lp_parts": [],
                "urls": [],
            }
            self._msg_depth = 1
            return

        if self._cur is None:
            return

        if tag not in ("br", "img", "hr", "meta", "link", "input", "source"):
            self._msg_depth += 1

        if self._cap_mode is not None:
            if tag not in ("br", "img", "hr", "meta", "link", "input", "source"):
                self._cap_depth += 1
            if tag == "br":
                target = self._cur["text_parts"] if self._cap_mode == "text" else self._cur["lp_parts"]
                target.append(" ")
            elif tag == "a" and attr.get("href"):
                self._cur["urls"].append(attr["href"])
            return

        if tag == "div" and "tgme_widget_message_text" in cls:
            self._cap_mode = "text"
            self._cap_depth = 1
        elif tag == "div" and "link_preview_title" in cls:
            self._cap_mode = "lp_title"
            self._cap_depth = 1
        elif tag == "div" and "link_preview_description" in cls:
            self._cap_mode = "lp_desc"
            self._cap_depth = 1
        elif tag == "a" and "tgme_widget_message_link_preview" in cls and attr.get("href"):
            self._cur["urls"].append(attr["href"])
        elif tag == "time" and attr.get("datetime") and not self._cur["datetime"]:
            self._cur["datetime"] = attr["datetime"]

    def handle_endtag(self, tag):
        if self._cur is None:
            return
        if tag in ("br", "img", "hr", "meta", "link", "input", "source"):
            return

        if self._cap_mode is not None:
            self._cap_depth -= 1
            if self._cap_depth <= 0:
                if self._cap_mode == "lp_title":
                    self._cur["lp_parts"].append(". ")
                self._cap_mode = None
                self._cap_depth = 0

        self._msg_depth -= 1
        if self._msg_depth <= 0:
            self.messages.append(self._cur)
            self._cur = None
            self._msg_depth = 0

    def handle_data(self, data):
        if self._cur is None or self._cap_mode is None:
            return
        if self._cap_mode == "text":
            self._cur["text_parts"].append(data)
        else:
            self._cur["lp_parts"].append(data)


_SPONSOR_DOMAINS = frozenset({
    "rainbet.com", "roobet.com", "stake.com", "stake.us", "1xbet.com", "1xbit.com",
    "bc.game", "bet365.com", "betway.com", "draftkings.com", "fanduel.com",
    "melbet.com", "22bet.com", "parimatch.com", "bovada.lv", "betmgm.com",
    "rollbit.com", "shuffle.com", "duelbits.com", "gamdom.com", "bitstarz.com",
    "bybit.com", "mexc.com", "bitget.com", "blofin.com", "bingx.com", "kucoin.com",
    "linktr.ee", "beacons.ai", "bio.link",
})
_AFFILIATE_QUERY_KEYS = frozenset({
    "ref", "aff", "affiliate", "promo", "referral", "invite", "bonus",
})
_MEDIA_EXT_RE = re.compile(r"\.(?:jpe?g|png|gif|webp|bmp|svg|mp4|webm|mov)$", re.I)


def _is_unwanted_link(url):
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or host in ("t.me", "telegram.me", "telegram.dog"):
        return True
    if any(host == d or host.endswith("." + d) for d in _SPONSOR_DOMAINS):
        return True
    if _MEDIA_EXT_RE.search(parsed.path or ""):
        return True
    for k, _ in urllib.parse.parse_qsl(parsed.query or "", keep_blank_values=True):
        if k.lower() in _AFFILIATE_QUERY_KEYS:
            return True
    return False


def _pick_external_url(urls, found_urls, ch, msg_id):
    for candidate in list(urls) + list(found_urls):
        clean = sanitize_http_url(candidate)
        if not clean or _is_unwanted_link(clean):
            continue
        return clean
    return f"https://t.me/{ch}/{msg_id}" if msg_id else f"https://t.me/{ch}"


def _parse_ts(dt_str):
    if not dt_str:
        return time.time()
    try:
        dt = datetime.datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        return dt.timestamp()
    except Exception:
        return time.time()


def _headline_from(text):
    clean = (text or "").replace("\n", " ").strip()
    parts = re.split(r"(?<=[.!?])\s+", clean, maxsplit=1)
    if len(parts) > 1 and 30 <= len(parts[0]) <= 150:
        return parts[0].strip()
    return _cut_words(clean, 150)


def _parse_channel_html(html_text, ch, pillar, trust, limit=8):
    parser = _TGPreviewParser()
    parser.feed(html_text or "")
    parser.close()
    items = []
    # t.me/s/ renders oldest -> newest; reverse so we pick the latest posts first.
    for msg in reversed(parser.messages):
        raw_text = "".join(msg["text_parts"]).strip()
        raw_lp = "".join(msg["lp_parts"]).strip()
        raw = raw_text or raw_lp
        if len(raw) < 40 and raw_lp and raw_text:
            raw = f"{raw_text} — {raw_lp}"
        if len(raw) < 40:
            continue
        text, found_urls = _clean_text(raw)
        if len(text) < 30 or _is_spam(text):
            continue
        post_ref = msg.get("data_post", "")
        msg_id = post_ref.split("/")[-1] if "/" in post_ref else ""
        link = _pick_external_url(msg.get("urls", []), found_urls, ch, msg_id)
        items.append({
            "title": _headline_from(text),
            "link": link,
            "summary": _cut_words(text, 500),
            "published": msg.get("datetime", ""),
            "ts": _parse_ts(msg.get("datetime", "")),
            "image": "",
            "source": ch,
            "pillar": pillar,
            "trust": trust,
            "via_channel": True,
        })
        if len(items) >= limit:
            break
    return items


def _fetch_public_channel(c, limit_per_channel=8):
    ch = c["name"]
    pillar = c.get("pillar", "geopolitics")
    trust = c.get("trust", 3)
    url = f"https://t.me/s/{urllib.parse.quote(ch)}"
    try:
        raw_bytes = safe_get(_SESSION, url, headers=UA, timeout=(5, 12), max_bytes=2_000_000)
        html_text = raw_bytes.decode("utf-8", errors="replace")
        return _parse_channel_html(html_text, ch, pillar, trust, limit=limit_per_channel), None
    except Exception as ex:
        return [], f"{ch}: {type(ex).__name__}: {str(ex)[:100]}"


def _fetch_private_channels(private_channels, limit_per_channel=8):
    if not private_channels:
        return []
    api_id = os.environ.get("API_ID", "").strip()
    api_hash = os.environ.get("API_HASH", "").strip()
    session = os.environ.get("TELEGRAM_SESSION_STRING", "").strip()
    if not (api_id and api_hash and session):
        return []
    try:
        from telethon.sync import TelegramClient
        from telethon.sessions import StringSession
        from telethon.errors import FloodWaitError
    except ImportError:
        print("listener: telethon not installed, skipping private channels.")
        return []
    items = []
    with TelegramClient(StringSession(session), int(api_id), api_hash) as client:
        for c in private_channels:
            ch = c["name"]
            try:
                msgs = client.get_messages(ch, limit=limit_per_channel)
                for m in msgs or []:
                    raw = (m.text or "").strip()
                    if len(raw) < 40:
                        continue
                    text, found_urls = _clean_text(raw)
                    if len(text) < 30 or _is_spam(text):
                        continue
                    entity_urls = [getattr(e, "url", None) for e in (m.entities or []) if getattr(e, "url", None)]
                    link = _pick_external_url(entity_urls, found_urls, ch, str(m.id))
                    items.append({
                        "title": _cut_words(text, 180).replace("\n", " "),
                        "link": link, "summary": _cut_words(text, 500),
                        "published": str(m.date), "ts": m.date.timestamp(),
                        "image": "", "source": ch,
                        "pillar": c.get("pillar", "geopolitics"),
                        "trust": c.get("trust", 3), "via_channel": True,
                    })
            except FloodWaitError as ex:
                print(f"listener: {ch} FloodWait {ex.seconds}s, stopping private fetch.")
                break
            except Exception as ex:
                print(f"listener: {ch} failed: {type(ex).__name__}: {str(ex)[:100]}")
    return items


def fetch_channel_posts(limit_per_channel=8, max_total=200):
    from concurrent.futures import ThreadPoolExecutor

    with open("config/sources.yaml") as f:
        cfg = yaml.safe_load(f)
    channels = cfg.get("telegram_channels", [])
    public_channels = [c for c in channels if not c.get("private")]
    private_channels = [c for c in channels if c.get("private")]

    items = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for ch_items, err in ex.map(lambda c: _fetch_public_channel(c, limit_per_channel), public_channels):
            if err:
                print(f"listener: {err}")
            items.extend(ch_items)
            if len(items) >= max_total:
                break

    if len(items) < max_total and private_channels:
        items.extend(_fetch_private_channels(private_channels, limit_per_channel))

    items = items[:max_total]
    print(f"listener: collected {len(items)} posts from Telegram channels.")
    return items
