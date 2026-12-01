"""Security, reliability, and content-quality regression tests.
Run: python tests/test_security.py
"""
import datetime
import json
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collector
import dedupe
import listener
import main as main_mod
import net
import publish
import rank
import summarize

fails = 0


def check(name, cond):
    global fails
    print(("OK  " if cond else "FAIL"), name)
    if not cond:
        fails += 1


# 1. HTML injection & URL scheme validation (SEC-2)
bad_links = [
    'https://evil.com/"><b>FAKE</b><a href="https://x.com',
    "javascript:alert(1)",
    "tg://resolve?domain=scam",
    "data:text/html,<script>alert(1)</script>",
    "https://good.com/\ninjected",
]
for idx, bad in enumerate(bad_links):
    it = {"title": "Headline", "link": bad, "source": "BBC World", "outlet": "BBC World", "pillar": "geopolitics"}
    blk = publish._story_block(1, it, {bad: "Summary"}, {})
    brk = publish.build_breaking([it], {bad: "Summary"}, {})[0]
    check(f"unsafe link #{idx} neutralized in story/breaking",
          "<a href=" not in blk and "<a href=" not in brk and "FAKE" not in blk)

good_q = "https://example.com/news?a=1&b=2"
blk_ok = publish._story_block(1, {"title": "T", "link": good_q, "source": "BBC World", "outlet": "BBC World", "pillar": "geopolitics"}, {good_q: "S"}, {})
check("valid link preserved and escaped", '<a href="https://example.com/news?a=1&amp;b=2">link</a>' in blk_ok)

# 2. SSRF blocking (SEC-4)
with patch("net.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 80))]):
    check("blocks loopback 127.0.0.1", net.validate_public_url("http://localhost/feed") is None)
with patch("net.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.169.254", 80))]):
    check("blocks cloud IMDS 169.254.169.254", net.validate_public_url("http://169.254.169.254/latest/meta-data/") is None)
with patch("net.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.5", 443))]):
    check("blocks RFC1918 10.0.0.5", net.validate_public_url("https://internal.corp/rss") is None)
with patch("net.socket.getaddrinfo", return_value=[(10, 1, 6, "", ("::1", 80, 0, 0))]):
    check("blocks IPv6 ::1", net.validate_public_url("http://[::1]/") is None)
check("blocks file:// scheme", net.validate_public_url("file:///etc/passwd") is None)
with patch("net.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
    check("allows public IP", net.validate_public_url("https://example.com/rss") == "https://example.com/rss")

# 3. Token redaction with valid and empty tokens (SEC-7)
check("redacts literal token",
      publish._redact_token("https://api.telegram.org/bot123:ABC/sendMessage", "123:ABC")
      == "https://api.telegram.org/bot<redacted-token>/sendMessage")
check("empty token does not corrupt error string",
      publish._redact_token("connection failed", "") == "connection failed")
try:
    publish._api("", "sendMessage", {"chat_id": "@x", "text": "hi"})
    check("empty token raises TelegramAPIError", False)
except publish.TelegramAPIError as ex:
    check("empty token raises TelegramAPIError", "missing TELEGRAM_BOT_TOKEN" in str(ex))

# 4. Reclassify election bug & pillar balance
spain = [
    {"title": "Conservatives win Spain's election but would need far right to govern", "summary": "", "pillar": "geopolitics", "source": "CNN"},
    {"title": "Army claims victory in eastern border region", "summary": "", "pillar": "geopolitics", "source": "BBC World"},
]
rank.reclassify(spain)
check("Spain election stays geopolitics", spain[0]["pillar"] == "geopolitics")
check("Military victory stays geopolitics", spain[1]["pillar"] == "geopolitics")

pool = [
    {"title": f"Premier League match {i}", "link": f"http://pl/{i}", "pillar": "entertainment", "source": "Sky", "_score": 10 - i * 0.1}
    for i in range(8)
] + [
    {"title": "New AI chip launched by startup", "link": "http://tech/1", "pillar": "tech", "source": "BBC Tech", "_score": 7},
    {"title": "Bitcoin ETF sees record inflows", "link": "http://cry/1", "pillar": "crypto", "source": "CoinDesk", "_score": 7},
]
grp = rank.pick_group_digest(pool, ["tech", "crypto", "entertainment"], limit=8, max_per_pillar=4)
ent_count = sum(1 for x in grp if x["pillar"] == "entertainment")
tech_count = sum(1 for x in grp if x["pillar"] == "tech")
cry_count = sum(1 for x in grp if x["pillar"] == "crypto")
check("NEWSROOM+ balanced against sport flood", ent_count <= 6 and tech_count == 1 and cry_count == 1)

# 5. Flag accuracy & no duplicates in FLAG_RULES
la_quake = {"title": "Moderate earthquake shakes Los Angeles area", "summary": "", "pillar": "geopolitics", "source": "CNA", "outlet": "CNA"}
check("LA earthquake from CNA gets US flag (not SG)", publish.story_flag(la_quake) == "🇺🇸")

global_cna = {"title": "Global shipping insurance rates climb sharply", "summary": "", "pillar": "geopolitics", "source": "CNA", "outlet": "CNA"}
check("Unlocated CNA story falls back to globe (not SG)", publish.story_flag(global_cna) == "🌍")

flags_seen = [flag for flag, _ in publish.FLAG_RULES]
check("No duplicate flags in FLAG_RULES", len(flags_seen) == len(set(flags_seen)))

nvidia_bbc = {"title": "How gaming chip maker Nvidia became an AI giant worth trillions", "summary": "The BBC breaks down its rise.", "pillar": "geopolitics", "source": "BBC Top", "outlet": "BBC Top"}
check("Nvidia BBC story gets US+AI icon (not UK)", publish.story_emoji(nvidia_bbc) == "🇺🇸🤖")
check("Kiev spelling maps to Ukraine flag", publish.story_flag({"title": "Multiple explosions in Kiev", "summary": "", "pillar": "geopolitics", "source": "DDGeopolitics"}) == "🇺🇦")
cleaned_tg, _ = listener._clean_text("Multiple explosions in Kiev 🔴@DDGeopolitics")
check("Strips trailing @handle tag in Telegram text", cleaned_tg == "Multiple explosions in Kiev")

# 6. Outlet normalization & non-English / promo filters
check("SEO outlet tail stripped", collector.normalize_outlet("ABC News - Breaking News, Latest News and Videos") == "ABC News")
check("Cyber Monday promo blocked", collector._is_promo("Save nearly 50% on OLED laptop this Cyber Monday", "http://x"))
check("Percent-off affiliate deal blocked", collector._is_promo("Save 24% on Acer's 11 in 1 USB C HUB", "http://x"))
check("Betting stats spam blocked", collector._is_promo("Al Qadsia Goals Stats 2026/27 (Kuwaiti Premier League): Over 2.5, BTTS and Clean Sheets", "http://x"))
check("Apple TV series gets film icon (not phone)",
      publish.story_emoji({"title": "Vince Vaughn's Apple TV Crime Series Has Its Fate Decided",
                           "summary": "", "pillar": "entertainment", "source": "CBR", "outlet": "CBR"}, "film") == "🎬")
check("Somali GNews headline filtered", collector._is_non_english("Uganda oo beenisay in askar looga dilay weerar ka dhacay Soomaaliya"))
check("English headline kept", not collector._is_non_english("Uganda starts Africa's first mRNA Ebola vaccine trial"))

# 7. Stateless t.me/s/ parser (standard post + link-preview-only post like nhkworld)
sample_html = """
<div class="tgme_widget_message_wrap">
  <div class="tgme_widget_message" data-post="nhkworld/101">
    <div class="tgme_widget_message_date"><time datetime="2026-11-30T01:00:00+00:00"></time></div>
    <a class="tgme_widget_message_link_preview" href="https://www3.nhk.or.jp/nhkworld/en/news/101/">
      <div class="link_preview_title">Japan parliament opens budget debate</div>
      <div class="link_preview_description">Lawmakers gather in Tokyo to discuss annual fiscal spending measures.</div>
    </a>
  </div>
</div>
<div class="tgme_widget_message_wrap">
  <div class="tgme_widget_message" data-post="AJENews_Official/202">
    <div class="tgme_widget_message_date"><time datetime="2026-11-30T02:00:00+00:00"></time></div>
    <div class="tgme_widget_message_text">Breaking updates on ceasefire talks in Geneva. <a href="javascript:alert(1)">bad</a> <a href="https://www.aljazeera.com/news/202">read</a></div>
  </div>
</div>
"""
nhk_items = listener._parse_channel_html(sample_html, "nhkworld", "geopolitics", 4, limit=8)
check("parses link-preview-only post (nhkworld)", len(nhk_items) == 2 and any("Japan parliament" in i["title"] for i in nhk_items))
aje_item = [i for i in nhk_items if "Geneva" in i["title"]][0]
check("picks safe external URL over javascript:", aje_item["link"] == "https://www.aljazeera.com/news/202")

# 8. Summarize Interactions API parsing, URL rejection & circuit breaker
class _FakeResp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


summarize.reset_stats()
ok_payload = {
    "steps": [{
        "type": "model_output",
        "content": [{"type": "text", "text": json.dumps({"category": "politics", "summary": "Lawmakers voted on the annual budget in Kampala."})}],
    }]
}
with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret-key"}), \
     patch.object(summarize._SESSION, "post", return_value=_FakeResp(200, ok_payload)) as m_post:
    cat, text = summarize.summarize_item("Budget vote", "Parliament debated the bill.", "NilePost")
    check("Interactions API parsed category+summary", cat == "politics" and "Kampala" in text)
    called_url = m_post.call_args.args[0]
    called_headers = m_post.call_args.kwargs["headers"]
    check("Gemini key in header, not URL", "test-secret-key" not in called_url and called_headers.get("x-goog-api-key") == "test-secret-key")

url_inject_payload = {
    "steps": [{
        "type": "model_output",
        "content": [{"type": "text", "text": json.dumps({"category": "crypto", "summary": "Claim bonus now at https://evil.example/drain"})}],
    }]
}
with patch.dict(os.environ, {"GEMINI_API_KEY": "test-secret-key"}), \
     patch.object(summarize._SESSION, "post", return_value=_FakeResp(200, url_inject_payload)):
    cat, text = summarize.summarize_item("BTC update", "Bitcoin traded steady today.", "CoinDesk")
    check("Rejects LLM summary containing URL and falls back", cat is None and "evil.example" not in text)

summarize.reset_stats()
with patch.dict(os.environ, {"GEMINI_API_KEY": "bad-key"}), \
     patch.object(summarize._SESSION, "post", return_value=_FakeResp(401, {})) as m_post:
    summarize.summarize_item("Title 1", "Summary 1", "BBC")
    summarize.summarize_item("Title 2", "Summary 2", "BBC")
    check("Circuit breaker trips after 401", summarize.get_stats()["tripped"] and m_post.call_count == 1)

# 9. Circular slot_label midnight wrap & URL canonicalization
check("23:30 UTC maps to Night Wrap", main_mod.slot_label(datetime.datetime(2026, 11, 30, 23, 30, tzinfo=datetime.timezone.utc)) == "Night Wrap")
check("02:30 UTC maps to Morning Wrap", main_mod.slot_label(datetime.datetime(2026, 11, 30, 2, 30, tzinfo=datetime.timezone.utc)) == "Morning Wrap")

u1 = "https://www.bbc.co.uk/news/world-123/?at_medium=RSS&at_campaign=rss&utm_source=tg#top"
u2 = "https://www.bbc.co.uk/news/world-123"
check("URL canonicalizer strips tracking params", dedupe._url_id(u1) == dedupe._url_id(u2))

# 10. HTML tag closing on truncation
cut = publish._html_cut("<b>Hello <i>world and more words here</i></b>", 18)
check("HTML cut closes open tags cleanly", cut.endswith("</i></b>"))

# 11. Telegram diversity, per-source cap, and expanded top-250 corroboration
now_ts = 9999999999
_DISTINCT = [
    "Global trade ministers agree on revised tariff schedule",
    "Solar battery storage capacity expands across southern Europe",
    "Red Sea container shipping rates climb amid insurance changes",
    "Central banks review cross-border instant payment rails",
    "Regional airlines add direct cargo flights to Nairobi",
    "Copper mining output dips following heavy seasonal rains",
    "Municipal utilities adopt automated leak detection sensors",
    "Parliament committee opens hearings on electoral spending",
    "Public hospitals roll out updated malaria screening kits",
    "Fiber submarine cable reaches coastal landing station",
]
rss_heavy = [
    {"title": _DISTINCT[i % len(_DISTINCT)] + (f" phase {i}" if i >= len(_DISTINCT) else ""), "summary": "",
     "link": f"https://bbc.example/{i}", "source": "BBC World", "outlet": "BBC World",
     "pillar": "geopolitics", "trust": 5, "ts": now_ts, "_score": 9 - i * 0.01}
    for i in range(95)
]
_TG_DISTINCT = [
    "Maritime insurers adjust Red Sea transit premiums upward",
    "Semiconductor equipment exports face tighter customs checks",
    "Regional currency reserves steady ahead of bond auction",
    "Legislators debate digital infrastructure funding bill",
    "Border customs posts introduce electronic cargo manifests",
]
tg_items = [
    {"title": _TG_DISTINCT[k], "summary": "",
     "link": f"https://t.me/ch{k}/1", "source": f"ch{k}", "outlet": f"ch{k}",
     "pillar": "geopolitics", "trust": 2, "ts": now_ts, "via_channel": True, "_score": 5}
    for k in range(5)
]
div_picks = rank.pick_group_digest(
    rss_heavy[:10] + tg_items, ["uganda", "geopolitics"],
    limit=12, max_per_pillar=7, max_per_source=2, min_telegram=4,
)
bbc_in_div = sum(1 for x in div_picks if x["source"] == "BBC World")
tg_in_div = {x["source"] for x in div_picks if x.get("via_channel")}
check("Digest picks 12 items with max 2 per source when pool allows", len(div_picks) == 12 and bbc_in_div <= 7 and len(tg_in_div) >= 4)

# Verify non-TG flood with only 1 TG source gets capped at 2 for BBC when other outlets exist
multi_rss = (
    [{"title": f"BBC story {i} distinct topic {i*17}", "link": f"http://b/{i}", "source": "BBC World", "pillar": "geopolitics", "_score": 9} for i in range(6)]
    + [{"title": f"SCMP story {i} distinct Asia {i*19}", "link": f"http://s/{i}", "source": "SCMP", "pillar": "geopolitics", "_score": 8} for i in range(6)]
    + [{"title": f"CNN story {i} distinct US {i*23}", "link": f"http://c/{i}", "source": "CNN", "pillar": "geopolitics", "_score": 7} for i in range(6)]
)
cap_picks = rank.pick_group_digest(multi_rss, ["geopolitics"], limit=6, max_per_source=2, min_telegram=0)
check("Per-source cap <=2 across diverse sources",
      all(sum(1 for x in cap_picks if x["source"] == s) <= 2 for s in ("BBC World", "SCMP", "CNN")))

# Verify top-250 corroborates TG story sitting past rank #80
corr_pool = rss_heavy + [
    {"title": "China approves new rare earth export rules for chipmakers", "summary": "",
     "link": "https://scmp.example/re", "source": "SCMP", "pillar": "geopolitics", "trust": 5, "ts": now_ts},
    {"title": "Beijing passes rare earth export rules targeting chipmakers", "summary": "",
     "link": "https://t.me/chinadream_EN/99", "source": "chinadream_EN", "pillar": "geopolitics",
     "trust": 2, "ts": now_ts - 40000, "via_channel": True},
]
scored_250 = rank.score_items(corr_pool)
tg_match = [x for x in scored_250 if x["source"] == "chinadream_EN"][0]
check("Top-250 corroborates low-trust TG channel past top 80", tg_match.get("_corroborated") is True)

# 14. Batched Gemini summarization (1 call for 12 items + URL rejection + HTTP fallback)
from unittest.mock import MagicMock

batch_items = [
    {"title": f"Story title {i}", "summary": f"Plain snippet text for story {i}.", "link": f"https://news.example/{i}", "source": "CNA"}
    for i in range(12)
]
mock_payload_items = [
    {"id": i, "category": "markets", "summary": f"Concise AI summary {i}." if i != 5 else "Visit https://spam.example/x now"}
    for i in range(12)
]
mock_resp = MagicMock(status_code=200)
mock_resp.json.return_value = {
    "steps": [{"type": "model_output", "content": [{"type": "text", "text": json.dumps({"items": mock_payload_items})}]}]
}
summarize.reset_stats()
with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
     patch.object(summarize._SESSION, "post", return_value=mock_resp) as post_mock:
    sums, cats = summarize.summarize_batch(batch_items)
st = summarize.get_stats()
check("Batched summarize makes 1 POST call for 12 items", post_mock.call_count == 1)
check("Batched summarize accepts 11 valid summaries and rejects URL summary to fallback",
      st["ai_ok"] == 11 and st["fallback"] == 1
      and sums["https://news.example/0"] == "Concise AI summary 0."
      and cats["https://news.example/0"] == "markets"
      and "https://spam.example" not in sums["https://news.example/5"]
      and "Plain snippet text for story 5." in sums["https://news.example/5"])

err_resp = MagicMock(status_code=500)
err_resp.raise_for_status.side_effect = RuntimeError("HTTP 500")
summarize.reset_stats()
with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
     patch.object(summarize._SESSION, "post", return_value=err_resp):
    fb_sums, fb_cats = summarize.summarize_batch(batch_items[:3])
fb_st = summarize.get_stats()
check("Batched summarize falls back cleanly on HTTP error",
      fb_st["fallback"] == 3 and fb_cats == {}
      and all("Plain snippet text" in fb_sums[it["link"]] for it in batch_items[:3]))

retry_429 = MagicMock(status_code=429, headers={"Retry-After": "1"})
retry_200 = MagicMock(status_code=200)
retry_200.json.return_value = {
    "steps": [{"type": "model_output", "content": [{"type": "text", "text": json.dumps({"items": [{"id": 0, "category": "ai", "summary": "Retried OK."}]})}]}]
}
summarize.reset_stats()
with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
     patch("summarize.time.sleep") as sleep_mock, \
     patch.object(summarize._SESSION, "post", side_effect=[retry_429, retry_200]):
    r_sums, r_cats = summarize.summarize_batch(batch_items[:1])
check("Batched summarize retries once on 429 before succeeding",
      sleep_mock.called and r_sums["https://news.example/0"] == "Retried OK." and r_cats["https://news.example/0"] == "ai")

# 15. Sponsor / gambling / affiliate / raw media link filtering in Telegram listener
check("Blocks rainbet sponsor link to t.me post",
      listener._pick_external_url(["http://rainbet.com/"], [], "BellumActaNews", "42") == "https://t.me/BellumActaNews/42")
check("Blocks roobet ref sponsor link to t.me post",
      listener._pick_external_url(["https://roobet.com/?ref=Goalfront"], [], "Premier_League_News_TG", "99") == "https://t.me/Premier_League_News_TG/99")
check("Blocks stake subdomain link",
      listener._pick_external_url(["https://sub.stake.com/offer"], [], "ch1", "7") == "https://t.me/ch1/7")
check("Blocks affiliate ref query param",
      listener._pick_external_url(["https://news.example.com/post?ref=sponsor"], [], "ch1", "8") == "https://t.me/ch1/8")
check("Blocks raw image attachment link",
      listener._pick_external_url(["https://techjaja.com/wp-content/uploads/2026/12/paxtel.jpg"], [], "techjaja", "10") == "https://t.me/techjaja/10")
check("Skips sponsor link and keeps subsequent clean news URL",
      listener._pick_external_url(["http://rainbet.com/", "https://aje.news/g122ji"], [], "AJENews_Official", "1") == "https://aje.news/g122ji")
check("Preserves clean article URL with utm params",
      listener._pick_external_url(["https://example.com/story?utm_source=tg"], [], "ch1", "11") == "https://example.com/story?utm_source=tg")

print(f"{'ALL SECURITY TESTS PASSED' if not fails else f'{fails} FAILURES'}")
sys.exit(1 if fails else 0)
