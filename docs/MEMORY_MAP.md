# Samvad — Project Memory Map

> Persistent institutional memory for **Samvad**, consolidated from the live codebase (`main` @ `b578aa6`) and archived Antigravity sessions ([Meta Social App Content Extractor](conversation://321e87d9-0aba-4ef3-9d0a-4adb1879fce3), [Deploying Sam-Vaad Online Website](conversation://0dea13e9-d10e-4c04-ad47-90543b945040)).
> **Security invariant:** This document contains **zero** secrets, API keys, passwords, or tokens—only variable names and non-secret operational metadata.

---

## 1. Project Identity & Provenance

| Attribute | Value |
| :--- | :--- |
| **Product Name** | **Samvad** *(originally prototyped Dec 4, 2026 as `VerityFeed`)* |
| **Mission** | Cross-platform social meta-aggregator ("Twitter killer") that surfaces **original content only** (no repost clutter or duplicates), filters engagement-bait/AI-slop noise, computes transparent **fact scores** (with optional grounded verification), and provides **native instant translation** across 27 languages. |
| **Workspace Path** | `/Users/sugu/git/samvad` *(migrated Dec 29, 2026 from `/Users/sugu/git/social-meta-app`; separated from unrelated `anti-jobhunter` Antigravity project)* |
| **Git Repository** | `https://github.com/SushilGujar/Sam-vaad.git` (`main` branch) |
| **Production URL** | `https://sam-vaad.online/` *(fallback: `https://frontend-production-ff70ffa4.up.railway.app`)* |
| **Admin Console** | `https://sam-vaad.online/admin` *(local: `http://127.0.0.1:8000/admin` or `https://localhost:8000/admin`)* |
| **Clients** | Editorial Web App (`frontend/`), Manifest V3 Chrome Extension (`extension/` v2.1.0), SwiftUI iOS App (`ios/` skeleton) |

---

## 2. System Architecture Map

```mermaid
flowchart TB
    subgraph Clients
        Web["Web Dashboard<br/>frontend/app-native.js + styles.css"]
        Worker["Sandboxed Connector SDK<br/>Web Worker (connector-sdk.js)"]
        Ext["Chrome Extension (MV3 v2.1)<br/>X / Meta / Threads / TikTok / Reddit"]
        iOS["SwiftUI iOS App<br/>ios/Samvad (iOS 17+)"]
    end

    subgraph Backend["FastAPI Single-Service Backend (Railway / Uvicorn)"]
        API["app/main.py<br/>GZip + Static Cache + REST"]
        Pipe["pipeline.py<br/>Dedup -> Noise -> Fingerprint/Sleep -> Enrich -> Blend -> Heatmaps"]
        Conn["connectors.py<br/>20 RSS + Bluesky + Mastodon + Reddit + X + Meta/Threads"]
        NLP["dedup.py · noise_filter.py · fact_scorer.py · translator.py"]
        Extras["blender.py · reader.py · digest.py · oauth.py · admin.py"]
        DB[("SQLite (/data/samvad.db)<br/>15 tables incl. LLM/Translation Caches")]
    end

    subgraph External["External Services & AI"]
        Social["Public Feeds & OAuth APIs<br/>Bluesky / Mastodon / Reddit / RSS / X / Meta"]
        LLMs["AI & Translation<br/>xAI Grok (prod) · Gemini (Search Grounding) · OpenAI · Google Translate"]
    end

    Web --> API
    Web <--> Worker
    Worker -->|"/api/connectors/fetch"| API
    Ext -->|"/api/feed/ingest (zero-OAuth)"| API
    iOS --> API

    API --> Pipe
    API --> Extras
    Pipe --> Conn
    Pipe --> NLP
    Pipe --> Extras
    Pipe <--> DB
    Extras <--> DB
    Conn --> Social
    NLP --> LLMs
```

### Subsystem & File Inventory

#### Backend (`backend/app/`)
| File | Responsibility |
| :--- | :--- |
| `main.py` | FastAPI app, `GZipMiddleware(minimum_size=1000)`, static cache middleware (`no-store` on HTML/admin; `max-age=31536000, immutable` on `/assets/*?v=...`), startup hook (`init_db`, `reset_stale_flood_lockouts_once`, `hydrate_env_from_store`), and all REST routes. |
| `schemas.py` | Pydantic models (`RawPost`, `ProcessedPost`, `FeedRequest`, `FeedResponse`, `FactBreakdown`, `TrendingTopic`, `DigestRequest/Response`, `ArticleExtractRequest/Response`, `ConnectorFetch/Resolve*`, etc.). *Python 3.9 compatible (`Optional[T]`, not `T \| None`).* |
| `services/pipeline.py` | End-to-end orchestrator: merges curated/user/custom/pasted/live posts → deduplicates → filters noise → drops hidden fingerprints & sleeping viewed posts → enriches concurrently (fact score, translation, media dedup/upgrade) → blends via MMR → extracts dual heatmaps (`Subject & News` + `Handles & Hashtags`). |
| `services/connectors.py` | Live connectors for 20 global RSS sites across 4 beats (`CURATED_RSS_BEATS`), Bluesky (ATProto + rotating discovery + reply/quote resolution), Mastodon (home/tag/public+media + parent hydration), Reddit (`.json` + `.rss` Atom fallback on 403/429), X (`note_tweet`, video/HLS, quote/repost folding), Meta (Facebook, Instagram, Threads), feed auto-discovery (`resolve_connector_source`), and raw paste parser. |
| `services/dedup.py` | Strips `RT @`/repost wrappers & tracking URLs (`utm_*`, `fbclid`, `igshid`); clusters via SHA-256 exact match, shared canonical URL (Jaccard ≥ 0.35), or 3-gram shingle Jaccard ≥ 0.58 / 64-bit SimHash Hamming ≤ 12 (token Jaccard ≥ 0.55). Preserves earliest original + `alternate_posts` for Multi-Angle drawers + merged comments. |
| `services/noise_filter.py` | Scores signal density `0–100` (base 88) penalizing engagement-bait, affiliate/crypto spam, AI-slop, clickbait caps, hashtag stuffing (`≥4`), and low-info text (never rejects media posts for short captions). Thresholds: `RELAXED=32`, `BALANCED=52`, `STRICT=68`. |
| `services/fact_scorer.py` | Deterministic `5–99` rubric (`source_credibility`, `citation_support`, `claim_specificity`, `corroboration_bonus`, `sensationalism_penalty`) + optional LLM refinement (`gemini-2.5-flash` with `google_search` grounding → `grounded=True`, xAI `grok-3-mini`, OpenAI `gpt-4o-mini`). |
| `services/translator.py` | 27 supported languages, script/stopword language detection, validation (`_looks_valid_translation`), in-flight dedup, 120s LLM failure cooldown, and 10-step fallback chain: passthrough → RAM/SQLite cache → Gemini → Grok → OpenAI → Google Cloud Translate v2 → Public Google Web Translate (`dict-chrome-ex`/`gtx`) → MyMemory → Local Lexicon → passthrough. |
| `services/blender.py` | Builds explicit taste profile (bookmarks/endorsements/follows vs hidden) and runs per-platform percentile normalization + exponential freshness decay (~14–20h) + greedy multi-axis MMR + serendipity slot every 4th item. |
| `services/reader.py` | SSRF-safe public URL validator (blocks private/loopback/link-local/reserved IPs pre- & post-DNS and across up to 5 redirects), `fetch_public_text_resource` (1.5 MB cap), BeautifulSoup article extractor (≤40 paragraphs), and concurrent paragraph translation. |
| `services/digest.py` | **Signal Briefing**: ranks top 40 posts by `fact_score + duplicate_count*14 + signal_score*0.25`, groups into 5 beats (`World & Policy`, `Tech & Engineering`, `Science & Space`, `Ideas & Culture`, `Social & Community`, max 4/beat), translates if needed. |
| `services/store.py` | SQLite persistence (`SAMVAD_DB_PATH`, default `backend/samvad.db`, prod `/data/samvad.db`) with `WAL` + `busy_timeout=5000` concurrency and 17 tables (multi-user `user_id` scoping across personal state + `users` and `api_tokens`). |
| `services/auth.py` | Multi-user PBKDF2-SHA256 authentication, HMAC-SHA256 signed `HttpOnly` `samvad_session` cookie (14d TTL), `ALLOW_PUBLIC_SIGNUP` toggle, and personal `sv_...` Chrome Extension bearer sync tokens (SHA-256 hashed). |
| `services/ratelimit.py` | Zero-dependency sliding-window rate limiter (`429 Retry-After`, respects `X-Forwarded-For`) protecting auth/admin login, LLM/translation/reader proxies, feed processing, and compose/ingest mutations. |
| `services/oauth.py` | PKCE + SQLite-backed CSRF states (`oauth_states` storing `user_id`, 10m TTL), dynamic Mastodon `/api/v1/apps`, X OAuth2 refresh, Bluesky `refreshSession`, Meta/Threads 60-day long-lived token exchange (`fb_exchange_token` / `th_refresh_token`), all isolated per `user_id`. |
| `services/admin.py` | `/admin` backend: 18-key allowlist (`CONFIG_FIELDS`, including `ALLOW_PUBLIC_SIGNUP` and `CORS_ORIGINS`), PBKDF2-SHA256 (`260k` iters), HMAC-SHA256 `HttpOnly` cookie (`samvad_admin_session`, 7d TTL), localhost-only bootstrap, `POST /api/admin/claim-owner-data`, secret masking, and live AI engine testers. |

#### Frontend (`frontend/`)
| File | Responsibility |
| :--- | :--- |
| `index.html` | Main SPA shell loading `/assets/styles.css?v=69` and `/assets/app-native.js?v=78` (cache-busted via `?v=`). Uses native `<dialog closedby="any">` and `[popover="auto"]`. *(Note: `frontend/app.js` is legacy/unreferenced.)* |
| `app-native.js` | Active ES module app: feed rendering, dual heatmaps (`Subject & News` + `Handles & Hashtags` with `title` tooltips), inline HLS/video/YouTube playback + lightbox, Full-Article Reader with paragraph highlights, Signal Briefing digest, Multi-Angle drawers, Compose modal, Two-Pane Profile/Settings modal, keyboard triage shortcuts (`/`, `n`, `d`, `j`/`k`, `r`, `b`, `t`, `x`, `f`, `Esc`), swipe gestures, and auto-refresh (`60s` default). |
| `styles.css` | `@layer reset, base, theme, components, utilities`; 4 themes (`system`, `light`, `dark`/Obsidian, `paper`/sepia), `Inter` + `Newsreader` typography, `forced-colors` & `prefers-reduced-motion`, uncropped `object-fit: contain` media, compact wrapped social pills (`max-inline-size: min(8.75rem, 100%)` / sidebar `minmax(0, 18.5rem)`). |
| `connector-sdk.js` | Sandboxed Web Worker JS connector runtime (8s timeout, `indexedDB` shadowed, 180s result cache) with 5 starter connectors (3Blue1Brown, Veritasium, The Pragmatic Engineer, One Useful Thing, The Changelog) proxying via `/api/connectors/fetch`. |
| `i18n.js` & `locales/{en,es}.json` | 27 translation target languages, English/Spanish UI chrome, automatic `dir="rtl"` for `ar`/`ur`/`fa`/`he`. |
| `admin.html` & `admin.js` | Dedicated `/admin` UI with 3 tabs: AI & Translation (with live test buttons), OAuth Apps (copyable callbacks), General & Health. |

#### Companion Clients & Tooling
- **Chrome Extension (`extension/`, MV3 v2.1.0):** Supports `sam-vaad.online` & `localhost:8000` across Threads, Facebook, Instagram, X/Twitter, Bluesky, Reddit, Mastodon, and TikTok. Content script (`extension/content/content.js`) extracts full DOM posts (`note_tweet`, quoted tweets, polls, video posters, `name=orig` images) and auto-syncs logged-in feeds to `POST /api/feed/ingest` at `$0` API cost (bypassing X/Meta API paywalls/restrictions). Validated by `tests/extension_check.mjs`.
- **iOS App (`ios/`):** Early Dec 6 SwiftUI skeleton (iOS 17+, XcodeGen `project.yml`, bundle ID `com.samvad.app`). Calls `POST api/feed/process` and `POST api/translate` (currently defaults to `https://localhost:8000`). Not yet updated with newer backend features or TestFlight signing.
- **Scripts (`scripts/`):** `run_server.py` (auto-enables local HTTPS when `certs/localhost.pem` & `certs/localhost-key.pem` exist for local OAuth testing), `generate_icons.py` (generates extension PNGs).

---

## 3. Data Layer, Caches & Key Formulas

### SQLite Tables (`store.py` — 15 Tables)
1. `user_posts` (composed & extension-synced `RawPost` rows; JSON `metadata` stores quotes/reposts/comments/media)
2. `bookmarks`
3. `endorsements`
4. `community_notes`
5. `followed_authors`
6. `post_views` — natural-log sleep per viewed session: `sleep_seconds = round(86400 * (1 + ln(sessions)))`
7. `post_fingerprints` — SHA-256 content fingerprints (indexed)
8. `hidden_posts` — permanent `Hide Forever` suppression by `post_id` and `fingerprint`
9. `oauth_tokens` — per-provider access/refresh tokens & expiry
10. `oauth_app_configs` — legacy/localhost OAuth client configs (cleared when `/admin` updates keys)
11. `app_settings` — admin config overrides, `_admin_password_hash`, `_admin_session_secret`, `migration:flood_limits_v2`
12. `oauth_states` — persistent CSRF/PKCE state (10m TTL, survives restarts)
13. `source_rate_limits` — optional exponential flood limiter (`900s` base → `86400s` max, disabled by default)
14. `translation_cache` — persistent SQLite LLM/API translation cache
15. `llm_fact_cache` — persistent SQLite LLM fact-scoring cache (with grounding sources)

### Cache TTLs & Polling Defaults
| Cache / Setting | Location | TTL / Limit |
| :--- | :--- | :--- |
| Frontend Auto-Refresh | `frontend/app-native.js` | `60s` default (never triggers uncached LLM loops) |
| Connector SDK Worker Cache | `frontend/connector-sdk.js` | `180s` |
| RSS Site Cache | `connectors.py` | `180s` |
| X Feed / User Cache | `connectors.py` | `180s` feed / `3600s` user / `900s` (or header) 429 cooldown |
| Full-Article Reader Cache | `reader.py` | `600s` (max 80 entries) |
| Translation / Fact RAM Caches | `translator.py` / `fact_scorer.py` | 2000 / 1500 entries + SQLite backing + `120s` LLM failure cooldown |
| Admin Session Cookie | `admin.py` | `7 days` (`604800s`) |

---

## 4. Product Decisions, UX Preferences & Hard Guardrails

### Core UX & Aesthetic Principles (User-Directed)
- **Content-first viewport:** No filter clutter above the fold—keep filter/source knobs inside Profile Settings (`<dialog>`); onboarding steps must remain skippable.
- **Brand & Header:** Double-diamond vector logo in top-left acts as **Home + Refresh** with subtle live pulse (no boxed "Live" pill). Expanding search stays strictly inside the middle header space. Fast 1-click language selector stays in the header.
- **Editorial Polish:** Themes `Obsidian` (dark), `Paper` (warm sepia), and `System`; `Newsreader` serif headlines with toggleable Sans/Serif reading font and `A- / A / A+` sizing; distraction-free full-screen Focus mode.
- **Clean Card Chrome:** Proportional **SVG radial pie gauge** (filled from 12 o'clock) for Fact Score; `Original` toggle always visible on translated posts; `Read here` integrated into the top-right Open Source icon; no redundant footer links or bottom domain chips; rejoin split pagination counters (`1/2`) inline.
- **Thread & Quote Fidelity:** Attach orphan comments to parent posts; on quote-reposts/retweets, show the original post cleanly with the commentary attached.
- **Dual Stacked Heatmaps:** **Subject & News** (special names, acronyms, proper nouns, uncommon words—no generic everyday words) stacked above **Handles & Hashtags** (wrapped cleanly inside the `18.5rem` rail, truncated with `…` and full `title` tooltip).
- **Rich Media & Video:** Dedicated `Videos` filter lens, inline HLS (`.m3u8` / `hls.js`), Mastodon `gifv`, inline YouTube embeds, swipe-safe media containers, and full lightbox.

### Non-Negotiable Guardrails
1. **Local-First Verification (Mandatory):** Run backend `unittest` suite, `node --check`, `node tests/extension_check.mjs`, and verify `http://127.0.0.1:8000/` before pushing or deploying to `https://sam-vaad.online/`.
2. **No Fake Views or Ungrounded "Verified" Badges:** Never synthesize view counts (enforced by `test_no_fake_views_synthesized_in_pipeline`); only mark fact scores grounded/verified when backed by real search grounding (e.g., Gemini `google_search` chunks).
3. **No Unverified Source Limits:** Keep `flood_limit: false` by default unless explicitly enabled by user/admin.
4. **Original Media Quality:** Retain native resolution (`maxresdefault`, `name=orig`, BBC `976`), uncropped framing (`object-fit: contain`), deduplicate multi-resolution CDN image variants (`canonical_image_key` / `image_resolution_score`), and never reject media posts for short captions.
5. **No Uncached LLM Calls in Polling Loops:** All LLM translation/fact calls must hit RAM + SQLite caches and respect `120s` failure cooldowns.
6. **Direct REST + Extension Sync over Social MCP:** Rejected social MCP servers for primary feed ingestion due to latency/auth overhead and lack of official personal-feed MCP support from X/Meta/Reddit.
7. **Cost & Token Discipline:** Batch verified commits to avoid redundant Railway builds; keep Railway App Sleeping + Edge CDN active; use lightweight models (`Hydrogen`/`Orchestrator`) for routine work and `Neon`/`Carbon` for architecture/root-cause debugging.

---

## 5. Production Infrastructure, DNS & OAuth Runbook

### Railway Hosting
- **Account / Workspace:** `SuGu` (`@sushilgujar`) / `SuGu's Projects` (`f8220f0e-a44b-42bc-ab6b-223addfce120`)
- **Project:** `Sam-vaad` (`dd60a0d5-253f-4986-9334-6442abb72c52`)
- **Environment:** `production` (`e89a8385-21f2-4d47-ae1d-a796535cf7b0`) | **Region:** `iad`
- **Service:** `samvad` (`89ac8f0d-f001-4b22-9253-97dd793e3fd5`) — single combined FastAPI + static frontend container, 1 replica, healthcheck `/api/health`, root `Dockerfile` (`python:3.11-slim`), `watchPatterns: ["/backend/**", "/frontend/**", "/Dockerfile"]`.
- **Persistent Volume:** `samvad-data` (`003c76b2-20e8-4205-9f65-f8cefa30c8fc`, 500 MB) mounted at `/data` → `SAMVAD_DB_PATH=/data/samvad.db`.
- **Cost & Edge Settings (tuned Dec 29):** `sleepApplication: true`, Edge `cdn: {"enabled": true, "htmlCaching": "never"}`. Observed 30-day usage: `~$3.10` (~72% memory, ~20% egress, ~4% CPU).

### DNS & Registrar (Namecheap)
- **Registrar:** Namecheap (`dns1.registrar-servers.com`, `dns2.registrar-servers.com`).
- **Apex (`sam-vaad.online`):** `ALIAS` → `bx8a28s7.up.railway.app` + `_railway-verify` `TXT` record. SSL active (`HTTP/2 200`).
- **Note:** Avoid Namecheap parking `A` record on `www.sam-vaad.online`.

### Environment Variables (Names Only)
- **Active on Railway `samvad`:** `PUBLIC_BASE_URL`, `SAMVAD_DB_PATH`, `ADMIN_PASSWORD_HASH`, `XAI_API_KEY`, `GROK_MODEL`, `META_APP_ID`, `META_APP_SECRET`, `META_LOGIN_CONFIG_ID`, `META_SCOPES`, `X_CLIENT_ID`, `X_CLIENT_SECRET`, plus leftover `NEXT_PUBLIC_API_URL` and a staged deletion for typo `X_CLINET_ID`.
- **Optional / Supported in Code:** `GEMINI_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_TRANSLATE_API_KEY`, `X_BEARER_TOKEN`, `THREADS_APP_ID`, `THREADS_APP_SECRET`, `META_ACCESS_TOKEN`, `ADMIN_PASSWORD`, `ADMIN_SESSION_SECRET`.

### OAuth Callbacks & Provider Consoles
| Provider | Production Callback URL | Notes / Console Requirements |
| :--- | :--- | :--- |
| **Meta (FB & IG)** | `https://sam-vaad.online/api/oauth/meta/callback` | Meta App `panchayat` (Facebook Login for Business, General + User access token). `sam-vaad.online` in App Domains; **Server IP allowlist must be empty** (dynamic Railway IPs). IG requires `instagram_basic` + `pages_show_list` + linked IG Business/Creator account. |
| **Threads** | `https://sam-vaad.online/api/oauth/threads/callback` | Requires separate `THREADS_APP_ID` & `THREADS_APP_SECRET` under *Use cases → Access the Threads API*. Never fall back to `META_APP_ID`. |
| **X** | `https://sam-vaad.online/api/oauth/x/callback` | OAuth 2.0 PKCE (`tweet.read users.read offline.access`), distinct from OAuth 1.0a Consumer Keys. Free API tier returns `403` on timelines/search → Chrome Extension sync is the `$0` path. |
| **Mastodon / Bluesky** | Dynamic `/api/oauth/mastodon/callback` · ATProto session | Mastodon auto-registers `/api/v1/apps` per instance; Bluesky uses App Password `createSession`. |

---

## 6. Chronological Evolution (Dec 4 – Dec 29, 2026)

| Date | Milestone / Commits | Highlights |
| :--- | :--- | :--- |
| **Dec 4–5** | Initial MVP (`VerityFeed`) | FastAPI NLP pipeline (`dedup`, `noise_filter`, `fact_scorer`, `translator`), semantic HTML5 UI, MV3 Chrome extension; pivoted immediately to content-first feed + header language toggle. |
| **Dec 6** | iOS & Docker scaffold | External creation of `ios/` SwiftUI project (`project.yml`, `Samvad.xcodeproj`) and root `Dockerfile`. |
| **Dec 10–11** | Rebrand to **Samvad** & Prod Deploy (`174fb1f`–`937a7ce`) | SQLite persistence, natural-log sleep, Composer, Bookmarks, Endorsements, Community Notes, `/admin`, Grok integration, local `mkcert` HTTPS, Railway single-service deploy to `sam-vaad.online` (replacing mistakenly deployed `anti-jobhunter`). |
| **Dec 12–14** | Live Feed & Dual Heatmaps (`85c009a`–`385149b`) | Background polling, `Hide Forever` + fingerprint suppression, parent comment attachment, quote-repost promotion, split `Subject & News` + `Handles & Hashtags` heatmaps. |
| **Dec 16–19** | Editorial Redesign & Integrity Reset (`799107c`–`a1b721c`) | Obsidian/Paper themes, Newsreader typography, lightbox, swipe gestures, Focus mode, removed fake views & ungrounded fact badges, Gemini Search grounding, double-diamond Home+Refresh logo. |
| **Dec 25** | Content Platform Expansion (`f646d38`–`f56d91c`) | 20 global RSS sites, `blender.py` MMR diversity mixer, reliable `dict-chrome-ex` translation fallback + `grok-3-mini`, Full-Article Reader + highlights, Signal Briefing digest, Multi-Angle drawers, sandboxed Web Worker Connector SDK (YouTube/Substack/Podcasts), TikTok extension support, SVG radial pie fact gauge. |
| **Dec 27** | Video, Unblocked Feeds & Media Quality (`6361398`–`a91b743`) | Inline HLS/`gifv`/YouTube playback, `Videos` lens, disabled unverified flood lockouts (`flood_limit: false`), multi-res image dedup + native-res upgrades (`object-fit: contain`), X API lookup caching. |
| **Dec 29** | Cost/Egress Tuning & Project Split (`0a16e7f`, `b578aa6`) | `AGENTS.md`, GZip + immutable asset caching, SQLite LLM caches, 60s poll / 180s TTLs, Railway Edge CDN + App Sleeping, heatmap sidebar overflow & handle wrapping fix, moved repo into dedicated `/Users/sugu/git/samvad` project. |

---

## 7. Hard-Won Lessons & Pitfalls Already Solved

- **Wrong repo / Railway `watchPatterns`:** Always verify workspace before deploying; Railway monorepo `watchPatterns` require leading `/` (`/backend/**`, `/frontend/**`, `/Dockerfile`).
- **OAuth & Meta/Threads API traps:**
  - Passing `META_APP_ID` to Threads triggers `error_code: 4476002`; `EAA...` Facebook tokens fail with HTTP `400` on `graph.threads.net` and `graph.instagram.com`.
  - Meta's *Server IP allowlist* throws `code 5` against Railway's dynamic IPs—keep it empty.
  - OAuth CSRF states must live in SQLite (`oauth_states`), not RAM, to survive container restarts.
  - Never expose OAuth client-secret forms publicly (`/api/oauth/{provider}/app-config` returns `403` off localhost).
- **LLM & Translation reliability:** `grok-2` was deprecated (use `grok-3-mini`); Google `gtx` can `429` and MyMemory can return corrupted strings → keep `dict-chrome-ex` fallback, `_looks_valid_translation()`, and `120s` LLM failure cooldowns.
- **Feed starvation traps:** `FLOOD_BURST_CAP=2` locked out RSS/SDK/FB for 12–15h (`flood_limit: false` default now); `650ms` intersection viewing slept unread posts; frontend `getVisibleSortedPosts()` previously re-sorted and undid backend MMR interleaving.
- **Python 3.9 compatibility:** Avoid PEP 604 `str | None` in Pydantic models (`Optional[str]` keeps local macOS Python 3.9 and Docker Python 3.11 both green).

---

## 8. Open Backlog & Pending Follow-Ups

1. **Railway Cleanup:** Accept or discard staged patch `patch:1bca64bc-fce6-437f-817d-836179088750` (removing typo env var `X_CLINET_ID`) and remove leftover `NEXT_PUBLIC_API_URL` from Railway `production`.
2. **Claim Legacy Owner Data on Prod (After Deploy):** After creating your owner account on `https://sam-vaad.online/`, optionally call `POST /api/admin/claim-owner-data` with your `user_id` to attach any pre-multiuser `'owner'` bookmarks/OAuth tokens to your member account.
3. **iOS App Parity & TestFlight (`ios/`):** Point `APIClient.swift` default URL to `https://sam-vaad.online`, add member auth/sync token support, signing team + app icon assets, and bring SwiftUI views up to parity.
4. **Server-Side OAuth Completion (Optional):** Complete Meta App Review (`instagram_basic`, `pages_show_list`), configure `THREADS_APP_ID`/`SECRET`, or add Google OAuth (`youtube.readonly`) if moving beyond Chrome Extension sync + public channel feeds.
5. **Future Scale / Features:** Migrate SQLite (`/data/samvad.db`, 1-replica limit) to PostgreSQL only if scaling past single-replica; optional C2PA/IPTC AI-media provenance badges and 60s briefing notifications.

---

## 9. Verification & Deployment Quick Commands

```bash
# 1. Backend tests (42 unittest cases)
cd backend && ../.venv/bin/python -m unittest discover -s tests -v

# 2. Frontend & Chrome Extension validation
node --check frontend/app-native.js && \
node --check frontend/connector-sdk.js && \
node --check extension/content/content.js && \
node tests/extension_check.mjs

# 3. Local dev server (HTTP or auto-HTTPS if certs/localhost*.pem exist)
python3 scripts/run_server.py
```
