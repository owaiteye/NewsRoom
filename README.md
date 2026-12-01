# NewsRoom — $0 serverless Telegram news digest bot

> **Live demo:** join [@generalintel on Telegram](https://t.me/generalintel)
> to see it in action — digests post daily, breaking news as it happens.

Turns RSS feeds, Google News, and public Telegram channels you follow into **short,
readable digests** posted to your Telegram channel — automatically, 4x a day,
with breaking-news alerts in between. No server, no paid APIs, no babysitting.

![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)

## What it does

- 📥 **Collects** from three tiers: direct RSS (~23 outlets), Google News RSS
  queries (covers regional press with unstable/no RSS), and public Telegram channels
  fetched statelessly via `https://t.me/s/<channel>` (no personal login needed).
- 🧹 **Dedupes** by canonicalized URL hash + RapidFuzz title match (7-day rolling state,
  stored in GitHub Actions Cache with no bot git commits).
- 🏆 **Ranks** by recency, source trust, pillar balance, and cross-source corroboration.
- ✨ **Summarizes** each story to one line with a free Gemini key via the Interactions API
  (`gemini-3.5-flash-lite` → `gemini-4-hydrogen`) — with an **offline fallback**, so the
  bot never dies if the key/quota fails.
- 📰 **Posts two digests per slot** to your channel:
  - 🌍 `NEWSROOM` — your region + world/geopolitics
  - ⚡ `NEWSROOM+` — tech, crypto/finance, entertainment/sport
- 🚨 **Breaking gate**: posts instantly only if 2+ independent sources report
  the same event (deduplicated to 1 alert per event) or a trusted wire says BREAKING — max 2/run.
- 🏳️ Stories carry **country-flag icons** (deterministic keyword map, title-first) and
  `via @source` attribution for Telegram forwards.

## How it works (free forever)

```
GitHub Actions (off-peak cron, ~540/2000 free min/month, read-only repo permissions)
  -> net.py       (SSRF protection, public IP checks, bounded downloads)
  -> collector.py (RSS + throttled Google News, parallel)
  -> listener.py  (public Telegram channel previews via t.me/s/, no login needed)
  -> dedupe.py    (state.json in Actions Cache, 7-day window)
  -> rank.py      (score + pillar balance + corroboration + breaking picks)
  -> summarize.py (Gemini Interactions API -> offline extractive fallback)
  -> publish.py   (hero photo + chunked HTML messages via Bot API)
```

## Setup (about 20 minutes, no server knowledge needed)

### 1. Telegram bot
1. Chat with **BotFather** → `/newbot` → save the token.
2. Add the bot as **Administrator** of your channel (only needs *Post Messages*).
3. Want to see a working example first? Join [@generalintel](https://t.me/generalintel) — it runs this exact bot.

### 2. Free Gemini key (optional but recommended)
1. Go to **Google AI Studio** → create an API key (free, no card).
2. Without it the bot still works — summaries fall back to extractive mode.

### 3. GitHub repo + secrets
1. Fork/clone this repo (default branch: `master`).
2. Repo → **Settings → Secrets → Actions** → add:
   - `TELEGRAM_BOT_TOKEN` — from step 1
   - `TELEGRAM_CHANNEL_ID` — e.g. `@yourchannel`
   - `GEMINI_API_KEY` — from step 2 (optional)
3. **Actions** tab → enable workflows. Scheduled runs post live;
   manual runs default to a dry-run preview in the logs.

### 4. Private Telegram channels (optional, not needed for public channels)
Public channels in `config/sources.yaml` require **no** login or session string.
Only if you add a private channel marked `private: true` do you need a Telethon session:
1. Create a **dedicated secondary** Telegram account (recommended — a Telethon
   `StringSession` grants full account control, NOT read-only access).
2. **my.telegram.org** → log in → **API development tools** → create app (`API_ID` + `API_HASH`).
3. Locally: `pip install "telethon>=1.46,<2" && python make_session.py`.
4. Add `API_ID`, `API_HASH`, `TELEGRAM_SESSION_STRING` to GitHub Secrets (never share them).
5. Revoke anytime: Telegram → Settings → Devices → terminate the session.

### 5. Make it yours
All curation lives in **`config/sources.yaml`** — feeds, Google News queries,
Telegram channels, trust levels, breaking keywords. No code changes needed.
Posting times are cron expressions in `.github/workflows/digest.yml`
(off-peak minutes around 06:17 / 12:17 / 18:17 / 00:17 East Africa Time).

## Local preview

```bash
pip install -r requirements.txt
cp .env.example .env   # fill tokens
python run_local.py            # safe dry-run preview
python run_local.py --live     # actually posts
python main.py --mode digest --dry-run
python main.py --mode breaking-only --dry-run
```

## Costs & limits

| Piece | Cost |
|---|---|
| GitHub Actions | $0 (uses ~540 of 2000 free min/mo) |
| Gemini summaries | $0 (~7k of 1M free tokens/day) |
| Telegram Bot API | $0, no limits that matter here |
| Server | none — there isn't one |

## Project layout

```
config/sources.yaml      all feeds, queries, channels, trust, keywords
net.py                   SSRF-safe HTTP helpers & URL sanitization
collector.py             RSS + throttled Google News fetching (threaded)
listener.py              stateless Telegram channel preview reader (t.me/s/)
make_session.py          optional helper for private channels only
dedupe.py / rank.py      dedupe, scoring, pillar balance, corroboration, breaking
summarize.py             Gemini Interactions API + offline fallback
publish.py               digest building, flags, HTML Telegram sending
main.py / run_local.py   entry points (Actions / phone-or-PC manual run)
.github/workflows/       digest.yml (4x/day), breaking.yml (hourly), test.yml
```

## Notes & fair use

- Forwarded Telegram items keep `via @channel` attribution with a link back.
- Summaries are one-line paraphrases, not full-text copies.
- Post at reasonable volumes; respect outlets' terms and your country's laws.

## License

MIT — see [LICENSE](LICENSE). Use it, fork it, run your own channel with it.

## Maintenance status

This is a personal project published as-is for anyone to use. The maintainer
is busy running a news channel, so **issues and pull requests may not be
reviewed — please fork freely** instead of waiting on upstream. Run the full
test suite (`python tests/test_flags.py && python tests/test_breaking.py && python tests/test_security.py`)
before any change.
