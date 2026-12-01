"""Publish via Telegram Bot HTTP API (no extra deps).

Layout per digest:
  msg 1: hero photo + SHORT caption (header + top story only, <=950 chars)
  msg 2..n: full digest split into <=3800-char chunks, blank line between stories
Breaking: single text message (or hero + text), same block-level chunking.
Per-story icons are country flags (deterministic); section headings keep emojis.
"""
import html as _html
import re
import time
import requests

from net import safe_head_image, sanitize_http_url

API = "https://api.telegram.org/bot{token}/{method}"
CHUNK = 3800
_SESSION = requests.Session()

PILLAR_EMOJI = {
    "uganda": "🇺🇬",
    "geopolitics": "🌍",
    "tech": "💻",
    "crypto": "💰",
    "entertainment": "🎬",
}
PILLAR_TITLE = {
    "uganda": "UGANDA & REGION",
    "geopolitics": "WORLD & GEOPOLITICS",
    "tech": "TECHNOLOGY",
    "crypto": "CRYPTO & FINANCE",
    "entertainment": "ENTERTAINMENT, SPORT & HEALTH",
}

# Country-flag rules: first/earliest match wins. Specific names BEFORE general ones
# ("south sudan" before "sudan", "equatorial guinea" before "guinea", ...).
FLAG_RULES = [
    ("🇺🇬", ("uganda", "ugandan", "kampala", "entebbe", "gulu", "jinja", "mbarara", "mbale", "lira", "mukono", "wakiso", "karamoja", "kasese", "makerere", "museveni", "bobi wine", "muhoozi", "updf", "omukama", "ntv uganda", "new vision", "daily monitor", "nilepost", "softpower", "chimpreports", "ug diplomat", "radionetwork")),
    ("🇰🇪", ("kenya", "kenyan", "nairobi", "mombasa", "kisumu", "ruto", "gachagua")),
    ("🇹🇿", ("tanzania", "tanzanian", "dodoma", "dar es salaam", "samia suluhu")),
    ("🇷🇼", ("rwanda", "rwandan", "kigali", "kagame")),
    ("🇨🇩", ("democratic republic of congo", "dr congo", "drc", "congo", "kinshasa")),
    ("🇨🇬", ("republic of congo", "congo-brazzaville", "brazzaville")),
    ("🇸🇸", ("south sudan", "juba")),
    ("🇧🇮", ("burundi", "gitega", "bujumbura")),
    ("🇿🇲", ("zambia", "lusaka")),
    ("🇿🇼", ("zimbabwe", "harare")),
    ("🇲🇼", ("malawi", "lilongwe")),
    ("🇿🇦", ("south africa", "south african", "johannesburg", "pretoria", "cape town", "springboks")),
    ("🇳🇬", ("nigeria", "lagos", "abuja", "tinubu")),
    ("🇬🇭", ("ghana", "accra", "modern ghana")),
    ("🇪🇬", ("egypt", "egyptian", "cairo", "sinai")),
    ("🇪🇹", ("ethiopia", "ethiopian", "addis ababa")),
    ("🇸🇴", ("somalia", "mogadishu")),
    ("🇸🇩", ("sudan", "sudanese", "khartoum")),
    ("🇲🇦", ("morocco", "rabat", "casablanca")),
    ("🇩🇿", ("algeria", "algiers")),
    ("🇹🇳", ("tunisia", "tunis")),
    ("🇱🇾", ("libya", "tripoli")),
    ("🇬🇶", ("equatorial guinea", "obiang", "malabo")),
    ("🇵🇬", ("papua new guinea", "papua", "port moresby")),
    ("🇬🇼", ("guinea-bissau", "bissau")),
    ("🇬🇳", ("guinea", "conakry")),
    ("🇸🇳", ("senegal", "dakar")),
    ("🇨🇲", ("cameroon", "yaounde")),
    ("🇨🇮", ("ivory coast", "abidjan")),
    ("🇲🇱", ("mali", "bamako")),
    ("🇧🇫", ("burkina faso", "ouagadougou")),
    ("🇳🇪", ("niger", "niamey")),
    ("🇹🇩", ("chad", "n'djamena")),
    ("🇦🇴", ("angola", "luanda")),
    ("🇲🇿", ("mozambique", "maputo")),
    ("🇺🇸", ("united states", "america", "american", "washington", "white house", "pentagon", "los angeles", "new york", "california", "texas", "chicago", "miami", "san francisco", "silicon valley", "wall street", "florida", "seattle", "boston", "hollywood", "atlanta", "trump", "biden", "witkoff", "us envoy", "u.s.", "us ")),
    ("🇺🇳", ("united nations", "un ", "security council", "guterres", "general assembly")),
    ("🇬🇧", ("britain", "british", "united kingdom", "england", "scotland", "wales", "london", "manchester", "liverpool", "edinburgh", "birmingham", "dover", "telegraph", "sky sports", "man city", "arsenal", "chelsea", "aston villa", "coventry", "hull city", "tottenham")),
    ("🇪🇺", ("european union", "european commission", "european parliament", "european", "eurozone")),
    ("🇫🇷", ("france", "french", "paris", "marseille", "lyon", "macron")),
    ("🇩🇪", ("germany", "german", "berlin", "munich", "frankfurt", "hamburg", "bundestag", "leipzig")),
    ("🇷🇺", ("russia", "russian", "moscow", "putin", "kremlin")),
    ("🇺🇦", ("ukraine", "ukrainian", "kyiv", "kiev", "zelensky", "yermak", "budanov")),
    ("🇧🇾", ("belarus", "minsk", "lukashenko")),
    ("🇵🇱", ("poland", "polish", "warsaw")),
    ("🇮🇹", ("italy", "italian", "rome", "milan", "meloni")),
    ("🇪🇸", ("spain", "spanish", "madrid", "barcelona", "hola", "vuelta", "la liga")),
    ("🇵🇹", ("portugal", "portuguese", "lisbon")),
    ("🇳🇱", ("netherlands", "dutch", "amsterdam", "hague", "ajax", "eredivisie", "psv", "feyenoord")),
    ("🇧🇪", ("belgium", "belgian", "brussels")),
    ("🇦🇹", ("austria", "austrian", "vienna")),
    ("🇨🇭", ("switzerland", "swiss", "geneva", "zurich", "bern")),
    ("🇮🇪", ("ireland", "irish", "dublin")),
    ("🇸🇪", ("sweden", "swedish", "stockholm")),
    ("🇳🇴", ("norway", "norwegian", "oslo")),
    ("🇩🇰", ("denmark", "danish", "copenhagen")),
    ("🇫🇮", ("finland", "finnish", "helsinki")),
    ("🇮🇸", ("iceland", "reykjavik")),
    ("🇱🇺", ("luxembourg",)),
    ("🇲🇹", ("malta", "valletta")),
    ("🇨🇾", ("cyprus", "nicosia")),
    ("🇪🇪", ("estonia", "tallinn")),
    ("🇱🇻", ("latvia", "riga")),
    ("🇱🇹", ("lithuania", "vilnius")),
    ("🇨🇿", ("czech", "prague")),
    ("🇸🇰", ("slovakia", "bratislava")),
    ("🇭🇺", ("hungary", "hungarian", "budapest")),
    ("🇷🇴", ("romania", "bucharest")),
    ("🇧🇬", ("bulgaria", "sofia")),
    ("🇬🇷", ("greece", "greek", "athens")),
    ("🇷🇸", ("serbia", "serbian", "belgrade")),
    ("🇭🇷", ("croatia", "croatian", "zagreb")),
    ("🇧🇦", ("bosnia", "sarajevo")),
    ("🇦🇱", ("albania", "tirana")),
    ("🇲🇰", ("macedonia", "skopje")),
    ("🇲🇪", ("montenegro", "podgorica")),
    ("🇸🇮", ("slovenia", "ljubljana")),
    ("🇲🇩", ("moldova", "chisinau")),
    ("🇬🇪", ("georgia", "georgian", "tbilisi")),
    ("🇦🇲", ("armenia", "armenian", "yerevan")),
    ("🇦🇿", ("azerbaijan", "azeri", "baku")),
    ("🇰🇿", ("kazakhstan", "astana", "almaty")),
    ("🇺🇿", ("uzbekistan", "tashkent")),
    ("🇹🇲", ("turkmenistan", "ashgabat")),
    ("🇰🇬", ("kyrgyzstan", "bishkek")),
    ("🇹🇯", ("tajikistan", "dushanbe")),
    ("🇲🇳", ("mongolia", "ulaanbaatar")),
    ("🇦🇫", ("afghanistan", "kabul", "taliban")),
    ("🇹🇷", ("turkiye", "turkey", "turkish", "ankara", "erdogan", "fenerbahce")),
    ("🇮🇱", ("israel", "israeli", "tel aviv", "netanyahu", "jerusalem")),
    ("🇵🇸", ("palestine", "palestinian", "gaza", "west bank", "ramallah", "hamas")),
    ("🇱🇧", ("lebanon", "lebanese", "beirut", "hezbollah")),
    ("🇸🇾", ("syria", "syrian", "damascus")),
    ("🇾🇪", ("yemen", "yemeni", "taiz", "houthi", "sanaa", "aden")),
    ("🇮🇷", ("iran", "iranian", "tehran", "khamenei", "bagheri", "okati")),
    ("🇮🇶", ("iraq", "iraqi", "baghdad")),
    ("🇸🇦", ("saudi", "riyadh")),
    ("🇦🇪", ("uae", "dubai", "abu dhabi", "emirates")),
    ("🇶🇦", ("qatar", "doha")),
    ("🇴🇲", ("oman", "muscat")),
    ("🇰🇼", ("kuwait",)),
    ("🇧🇭", ("bahrain",)),
    ("🇯🇴", ("jordan", "amman")),
    ("🇨🇳", ("china", "chinese", "beijing", "shanghai", "shenzhen", "guangzhou", "xi jinping", "xinhua", "cgtn")),
    ("🇹🇼", ("taiwan", "taipei")),
    ("🇭🇰", ("hong kong",)),
    ("🇯🇵", ("japan", "japanese", "tokyo", "osaka", "kyoto")),
    ("🇰🇵", ("north korea", "pyongyang", "kim jong")),
    ("🇰🇷", ("south korea", "korea", "seoul")),
    ("🇮🇳", ("india", "indian", "delhi", "mumbai", "bangalore", "bengaluru", "hyderabad", "chennai", "modi")),
    ("🇵🇰", ("pakistan", "islamabad", "karachi")),
    ("🇧🇩", ("bangladesh", "dhaka")),
    ("🇱🇰", ("sri lanka", "colombo")),
    ("🇳🇵", ("nepal", "kathmandu")),
    ("🇲🇲", ("myanmar", "burma", "naypyidaw", "yangon")),
    ("🇹🇭", ("thailand", "bangkok")),
    ("🇻🇳", ("vietnam", "hanoi")),
    ("🇰🇭", ("cambodia", "phnom penh")),
    ("🇮🇩", ("indonesia", "jakarta")),
    ("🇲🇾", ("malaysia", "kuala lumpur")),
    ("🇸🇬", ("singapore",)),
    ("🇵🇭", ("philippines", "manila")),
    ("🇦🇺", ("australia", "sydney", "canberra", "melbourne")),
    ("🇳🇿", ("new zealand", "auckland", "wellington", "all blacks")),
    ("🇨🇦", ("canada", "ottawa", "toronto")),
    ("🇲🇽", ("mexico", "mexico city")),
    ("🇧🇷", ("brazil", "brasilia", "sao paulo", "lula")),
    ("🇦🇷", ("argentina", "buenos aires", "milei")),
    ("🇧🇴", ("bolivia", "la paz", "viacha")),
    ("🇨🇱", ("chile", "santiago")),
    ("🇨🇴", ("colombia", "bogota")),
    ("🇻🇪", ("venezuela", "caracas", "maduro")),
    ("🇵🇪", ("peru", "lima")),
    ("🇪🇨", ("ecuador", "quito")),
    ("🇨🇺", ("cuba", "havana")),
]

# HQ-location fallback: used only when the text names NO country.
# (Event location always wins: "Boeing opens Berlin plant" -> DE, not US.)
COMPANY_FLAGS = {
    "boeing": "🇺🇸", "palantir": "🇺🇸", "lockheed": "🇺🇸", "raytheon": "🇺🇸",
    "northrop": "🇺🇸", "spacex": "🇺🇸", "openai": "🇺🇸", "anduril": "🇺🇸",
    "nvidia": "🇺🇸", "anthropic": "🇺🇸", "google": "🇺🇸", "microsoft": "🇺🇸",
    "meta": "🇺🇸", "amazon": "🇺🇸",
    "airbus": "🇪🇺", "roscosmos": "🇷🇺", "cnec": "🇨🇳",
    "tsmc": "🇹🇼", "asml": "🇳🇱",
}

# Company-specialty topic icons: checked BEFORE the AI category.
# (Boeing makes planes -> jet, even in a Germany story.)
COMPANY_TOPIC = {
    "boeing": "✈️", "airbus": "✈️", "lockheed": "✈️", "raytheon": "✈️",
    "northrop": "✈️", "embraer": "✈️", "anduril": "✈️",
    "spacex": "🚀", "blue origin": "🚀", "nasa": "🚀", "roscosmos": "🚀",
    "palantir": "🤖", "openai": "🤖", "anthropic": "🤖", "nvidia": "🤖",
    "apple tv+": "🎬", "apple tv": "🎬",
    "apple": "📱", "samsung": "📱",
    "tesla": "🚗", "toyota": "🚗", "byd": "🚗",
    "coinbase": "🪙", "binance": "🪙",
}

# AI-category icons (Gemini picks ONE category per story, same free call).
CATEGORY_EMOJI = {
    "conflict": "🪖", "aviation": "✈️", "naval": "🚢", "explosion": "💥",
    "space": "🚀", "ai": "🤖", "crypto": "🪙", "markets": "📈",
    "football": "⚽", "sport": "🏅", "film": "🎬", "gaming": "🎮",
    "health": "🦠", "politics": "🏛️", "diplomacy": "🤝", "justice": "⚖️",
    "business": "💼", "agriculture": "🌱", "disaster": "🌋", "other": "",
}
CATEGORIES = sorted(k for k in CATEGORY_EMOJI if k != "other") + ["other"]

# Domestic/regional outlet origin fallback (excludes global wires like BBC/CNA/SCMP
# so world stories without a named country don't inherit the broadcaster's HQ flag).
OUTLET_FLAGS = {
    "Telegraph": "🇬🇧",
    "Daily Monitor": "🇺🇬", "New Vision": "🇺🇬", "NilePost": "🇺🇬",
    "ChimpReports": "🇺🇬", "dailymonitor": "🇺🇬", "africaintel": "🌍",
    "techishkenya": "🇰🇪",
    "Goal": "🇬🇧", "LiveScore": "🇬🇧", "Premier League": "🇬🇧",
    "BBC Sport": "🇬🇧", "Sky Sports": "🇬🇧",
}


class TelegramAPIError(RuntimeError):
    """Typed Telegram Bot API error carrying HTTP status & retry hints."""

    def __init__(self, message, status_code=None, description="", retry_after=None):
        super().__init__(message)
        self.status_code = status_code
        self.description = description
        self.retry_after = retry_after


def _word_hit(text, word):
    """Short tokens match whole-word only ('nio' must not fire on 'opinion');
    longer phrases use substring (they already carry context)."""
    w = word.strip()
    if len(w) <= 4:
        return re.search(r"\b" + re.escape(w) + r"s?\b", text) is not None
    return w in text


def _hit_pos(text, word):
    """Position of a word hit, or None. Short tokens match whole-word only."""
    w = word.strip()
    if len(w) <= 4:
        m = re.search(r"\b" + re.escape(w) + r"s?\b", text)
        return m.start() if m else None
    i = text.find(w)
    return i if i >= 0 else None


def _item_text(it):
    return f" {(it.get('title') or '')} {(it.get('summary') or '')} ".lower()


def _earliest_flag_in(text):
    best, best_pos = None, None
    for flag, words in FLAG_RULES:
        for w in words:
            p = _hit_pos(text, w)
            if p is not None and (best_pos is None or p < best_pos):
                best, best_pos = flag, p
    return best


def _flag_specific(it):
    """True when the flag names a real place/company/outlet — not a pillar fallback."""
    text = _item_text(it)
    if _earliest_flag_in(text):
        return True
    for company in COMPANY_FLAGS:
        if _hit_pos(text, company) is not None:
            return True
    return (it.get("outlet") or it.get("source") or "") in OUTLET_FLAGS


def story_flag(it):
    """Flag = WHERE the story happens (title location first, then summary, then company HQ,
    then domestic outlet origin, else pillar emoji)."""
    title_text = f" {(it.get('title') or '')} ".lower()
    hit = _earliest_flag_in(title_text)
    if hit:
        return hit
    summary_text = f" {(it.get('summary') or '')} ".lower()
    hit = _earliest_flag_in(summary_text)
    if hit:
        return hit
    full_text = f"{title_text} {summary_text}"
    for company, flag in COMPANY_FLAGS.items():
        if _hit_pos(full_text, company) is not None:
            return flag
    outlet = (it.get("outlet") or it.get("source") or "")
    if outlet in OUTLET_FLAGS:
        return OUTLET_FLAGS[outlet]
    return PILLAR_EMOJI.get(it.get("pillar"), "📰")


def story_topic(it, category=None):
    """Topic icon: known-company specialty first, then the AI category."""
    text = _item_text(it)
    for company, emoji in COMPANY_TOPIC.items():
        if _hit_pos(text, company) is not None:
            return emoji
    if category in CATEGORY_EMOJI:
        return CATEGORY_EMOJI[category]
    return ""


def story_emoji(it, category=None):
    """Full story icon: flag + topic (e.g. 🇩🇪✈️). Topic collapses when it
    repeats the flag (no 🎬🎬). When the flag is only a generic-pillar
    fallback, the topic stands alone (⚽, not 🎬⚽) — except the home-region
    pillar, whose flag is identity (🇺🇬🌱)."""
    flag = story_flag(it)
    topic = story_topic(it, category)
    if topic and topic != flag:
        if _flag_specific(it) or it.get("pillar") == "uganda":
            return flag + topic
        return topic
    return flag


def _redact_token(msg, token):
    if token:
        msg = msg.replace(token, "<redacted-token>")
    return re.sub(r"bot[^/\s]+/", "bot<redacted-token>/", msg)


def _api(token, method, payload, timeout=25):
    """Bot-API call. Redacts the token from any error."""
    if not token:
        raise TelegramAPIError(f"telegram/{method}: missing TELEGRAM_BOT_TOKEN")
    try:
        r = _SESSION.post(API.format(token=token, method=method), json=payload, timeout=(5, timeout))
        if not r.ok:
            desc = ""
            retry_after = None
            try:
                err_json = r.json()
                desc = err_json.get("description", "")
                retry_after = (err_json.get("parameters") or {}).get("retry_after")
            except Exception:
                desc = r.text[:200]
            msg = _redact_token(f"HTTP {r.status_code}: {desc}", token)
            raise TelegramAPIError(
                f"telegram/{method}: {msg}",
                status_code=r.status_code,
                description=desc,
                retry_after=retry_after,
            )
        return r.json()
    except TelegramAPIError:
        raise
    except Exception as ex:
        msg = _redact_token(str(ex), token)
        raise TelegramAPIError(f"telegram/{method}: {msg}") from None


def _plain(text):
    """Strip HTML tags for the plain-text fallback send."""
    t = re.sub(r'<a\s+href="[^"]*">(.*?)</a>', r"\1", text or "")
    return re.sub(r"</?[a-z]+[^>]*>", "", t)


def _clean(text):
    text = _html.unescape(text or "")
    text = text.replace("\xa0", " ").replace("&nbsp;", " ")
    # source markup artifacts (africaintel uses **bold**, [...] asides)
    return text.replace("*", "")


def _outlet(it):
    return it.get("outlet") or it.get("source", "?")


def esc(text):
    """HTML-escape user content (titles, summaries, outlets)."""
    return _html.escape(text or "", quote=False)


def _url(u):
    clean = sanitize_http_url(u or "")
    if not clean:
        return ""
    return _html.escape(clean, quote=True)


def _close_open_tags(html_fragment):
    """Close any unclosed <b>, <i>, <a> tags after truncation."""
    stack = []
    for m in re.finditer(r"<(/?)(b|i|a)(?:\s+[^>]*)?>", html_fragment, flags=re.I):
        is_close = m.group(1) == "/"
        tag = m.group(2).lower()
        if not is_close:
            stack.append(tag)
        elif tag in stack:
            # pop up to matching tag
            idx = len(stack) - 1 - stack[::-1].index(tag)
            stack = stack[:idx]
    for tag in reversed(stack):
        html_fragment += f"</{tag}>"
    return html_fragment


def _html_cut(text, limit):
    """Truncate HTML without splitting a tag in half, closing any open tags."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    cut = re.sub(r"<[^>]*$", "", cut).rstrip()
    return _close_open_tags(cut)


def cut_words(text, limit):
    """Truncate at a word boundary, never mid-word; no dangling brackets."""
    text = (text or "").strip()
    if len(text) <= limit:
        return re.sub(r"\s*[\(\[]\s*$", "", text).strip()
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:—-.")
    return re.sub(r"\s*[\(\[]\s*$", "", cut).strip() + "…"


def _story_block(num, it, summaries, categories=None):
    s = summaries.get(it["link"], it["title"])
    cat = (categories or {}).get(it["link"])
    corr = " ✅ 2 sources" if it.get("_corroborated") else ""
    if it.get("via_channel"):
        src = f" — via <b>@{esc(_clean(it['source']))}</b>"
    else:
        src = f" — <b>{esc(_clean(_outlet(it)))}</b>"
    safe_u = _url(it.get("link"))
    link_html = f' <a href="{safe_u}">link</a>' if safe_u else ""
    return (
        f"{num}. {story_emoji(it, cat)} <b>{esc(_clean(cut_words(it['title'], 200)))}</b>{esc(corr)}\n"
        f"   {esc(_clean(cut_words(s, 200)))}{src}{link_html}\n"
    )


def _hi_res(url):
    """Upgrade known thumbnail patterns to larger variants."""
    u = url or ""
    # BBC iChef: /ace/standard/240/ (tiny) -> 976 (large). Same for /ws/ sizes.
    u = re.sub(r"/ace/standard/\d+/", "/ace/standard/976/", u)
    u = re.sub(r"/ace/ws/\d+/", "/ace/ws/976/", u)
    return u


_SKIP_IMG = ("pixel", "1x1", "spacer", "blank", "transparent", "placeholder")


def _img_ok(url, timeout=10):
    return safe_head_image(
        _SESSION,
        url,
        headers={"User-Agent": "NewsRoomBot/1.0"},
        timeout=(5, timeout),
    )


def resolve_image(url):
    """Return a validated, preferably hi-res image URL, or ''."""
    if not url or any(s in url.lower() for s in _SKIP_IMG):
        return ""
    if not sanitize_http_url(url):
        return ""
    big = _hi_res(url)
    if big != url and _img_ok(big):
        return big
    return url if _img_ok(url) else ""


def pick_hero(items):
    """Prefer images from wires with reliable hotlinking, else first available.
    Upgrades to hi-res and HEAD-validates so we never post pixelated/broken heroes."""
    trusted = ("BBC", "CNA", "SCMP", "RT", "NHK", "CoinDesk", "Cointelegraph",
               "Telegraph", "AlJazeera", "africaintel", "BellumActaNews")
    ordered = sorted(items, key=lambda it: not str(it.get("source", "")).startswith(trusted))
    for it in ordered:
        if it.get("image"):
            good = resolve_image(it["image"])
            if good:
                return good
    return ""


def _chunk_blocks(blocks, limit=CHUNK):
    chunks, cur = [], ""
    for b in blocks:
        addition = b + "\n"
        if cur and len(cur) + len(addition) > limit:
            chunks.append(cur.rstrip())
            cur = ""
        cur += addition
    if cur.strip():
        chunks.append(cur.rstrip())
    return chunks


def build_digest_chunks(slot_label, date_label, items, summaries, categories=None,
                        digest_title="NEWSROOM", header_emoji="🌍", pillars=None,
                        footer='<i>#digest • Full stories via links • via NewsRoom</i>'):
    header = f"<b>{esc(slot_label)} | {esc(date_label)}</b>\n"
    order = list(pillars) if pillars else ["uganda", "geopolitics", "tech", "crypto", "entertainment"]
    grouped = {p: [] for p in order}
    for it in items:
        grouped.setdefault(it.get("pillar", "geopolitics"), []).append(it)

    body_blocks = []
    n = 1
    top = items[:3]
    if top:
        body_blocks.append("🔥 <b>TOP STORIES</b>\n")
        for it in top:
            body_blocks.append(_story_block(n, it, summaries, categories))
            n += 1
    for p in order:
        rest = [x for x in grouped.get(p, []) if x not in top]
        if not rest:
            continue
        body_blocks.append(f"{PILLAR_EMOJI.get(p, '📰')} <b>{esc(PILLAR_TITLE.get(p, p.upper()))}</b>\n")
        for it in rest:
            body_blocks.append(_story_block(n, it, summaries, categories))
            n += 1
    body_blocks.append(footer)

    # photo caption: wrap/date header + top story (caption cap = 1024)
    first = top[0] if top else items[0]
    caption = (
        header + "🔥 <b>TOP STORY</b>\n" +
        _story_block(1, first, summaries, categories)
    )
    caption = _html_cut(caption, 950)
    return caption, _chunk_blocks(body_blocks, CHUNK)


def build_breaking(items, summaries, categories=None):
    # Title-less breaking posts: icons + summary + source only.
    lines = []
    for it in items:
        s = summaries.get(it["link"], it["title"])
        cat = (categories or {}).get(it["link"])
        if it.get("via_channel"):
            src = f" — via <b>@{esc(_clean(it['source']))}</b>"
        else:
            src = f" — <b>{esc(_clean(_outlet(it)))}</b>"
        safe_u = _url(it.get("link"))
        link_html = f' <a href="{safe_u}">link</a>' if safe_u else ""
        lines.append(f"{story_emoji(it, cat)} {esc(_clean(cut_words(s, 220)))}{src}{link_html}\n")
    lines.append("<i>Developing story • verify via links • via NewsRoom</i>")
    return _chunk_blocks(lines, CHUNK)


def _join_button(join_url):
    safe_u = sanitize_http_url(join_url or "")
    if not safe_u:
        return None
    return {"inline_keyboard": [[{"text": "📣 Join the Newsroom", "url": safe_u}]]}


def _is_html_parse_error(ex):
    if not isinstance(ex, TelegramAPIError) or ex.status_code != 400:
        return False
    desc = (ex.description or str(ex)).lower()
    return any(w in desc for w in ("parse", "entity", "tag", "utf-8"))


def _send_message_resilient(token, payload):
    try:
        return _api(token, "sendMessage", payload)
    except TelegramAPIError as ex:
        if ex.status_code == 429 and ex.retry_after:
            time.sleep(min(float(ex.retry_after), 30.0))
            return _api(token, "sendMessage", payload)
        if _is_html_parse_error(ex):
            print(f"html parse rejected ({ex}), retrying plain text")
            plain_payload = dict(payload)
            plain_payload.pop("parse_mode", None)
            plain_payload["text"] = _plain(payload["text"])
            return _api(token, "sendMessage", plain_payload)
        raise


def send_digest(channel, token, caption, chunks, hero_image="", dry_run=False, join_url=None):
    if dry_run:
        print("── DRY RUN (no post) ──")
        print(f"[photo: {hero_image or 'none'}]\nCAPTION:\n{caption}\n")
        for i, c in enumerate(chunks, 1):
            print(f"--- MESSAGE {i}/{len(chunks)} ---\n{c}\n")
        if join_url:
            print(f"[join button: {join_url} on last message]")
        return {"ok": True, "dry_run": True, "messages": 1 + len(chunks)}
    sent = []
    if hero_image:
        try:
            sent.append(_api(token, "sendPhoto", {
                "chat_id": channel,
                "photo": hero_image,
                "caption": _html_cut(caption, 1000),
                "parse_mode": "HTML",
            }))
        except Exception as ex:
            print(f"sendPhoto failed ({ex}), posting text only")
    for i, c in enumerate(chunks):
        payload = {
            "chat_id": channel,
            "text": c,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": False},
        }
        if join_url and i == len(chunks) - 1:
            btn = _join_button(join_url)
            if btn:
                payload["reply_markup"] = btn
        sent.append(_send_message_resilient(token, payload))
    return {"ok": True, "messages": len(sent)}


def send_breaking(channel, token, chunks, hero_image="", dry_run=False, join_url=None):
    if dry_run:
        print("── DRY RUN breaking (no post) ──")
        for i, c in enumerate(chunks, 1):
            print(f"--- BREAKING {i}/{len(chunks)} ---\n{c}\n")
        return {"ok": True, "dry_run": True}
    if hero_image and chunks:
        try:
            _api(token, "sendPhoto", {
                "chat_id": channel,
                "photo": hero_image,
                "caption": _html_cut(chunks[0], 1000),
                "parse_mode": "HTML",
            })
            chunks = chunks[1:] if len(chunks) > 1 else []
        except Exception as ex:
            print(f"breaking sendPhoto failed ({ex})")
    for i, c in enumerate(chunks):
        payload = {
            "chat_id": channel,
            "text": c,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": False},
        }
        if join_url and i == len(chunks) - 1:
            btn = _join_button(join_url)
            if btn:
                payload["reply_markup"] = btn
        _send_message_resilient(token, payload)
    return {"ok": True}
