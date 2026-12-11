# Samvad — Cross-Platform Social Meta App

Samvad is a full-stack social meta-aggregator + Manifest V3 Chrome extension that:
1. **Extracts Original Content Only & Deduplicates**: Strips repost wrappers (`RT @`, `Reposted from`), normalizes tracking URLs (`utm_*`, `fbclid`, `igshid`), and clusters exact & near-duplicate posts using 64-bit SimHash + 3-gram Jaccard similarity so only the earliest primary original post appears.
2. **Filters Noisy Content**: Scores signal density (`0–100`) to filter out engagement-bait, affiliate/crypto spam, AI-slop thread intros, emoji-only reactions, and rage-bait caps.
3. **Inbuilt Fact Score (`0–100`)**: Evaluates source credibility, primary citations (`.gov`, `.edu`, `arxiv.org`, `esa.int`, DOI links), claim specificity, cross-platform corroboration, and sensationalism penalties—plus optional refinement via Gemini or OpenAI when API keys are configured.
4. **Native Translation**: Automatically detects source language (`es`, `fr`, `de`, `ja`, `zh-CN`, `hi`, `pt`, `ar`, `ko`, `ta`, `en`) and translates posts into the user's preferred language using Gemini, OpenAI, Google Cloud Translate, or the built-in zero-key local translation engine.

## Project Structure

- `backend/` — FastAPI server, NLP pipeline (`dedup.py`, `noise_filter.py`, `fact_scorer.py`, `translator.py`), and connectors (Meta Threads Graph API, Bluesky, Mastodon, Reddit, RSS, curated multilingual stream, and raw paste importer).
- `frontend/` — Accessible web dashboard built with semantic HTML5 (`<dialog>`, `[popover]`, `<details>`, `<search>`), modern CSS (`@layer`, `light-dark()`, `prefers-color-scheme`, `forced-colors`), and ES modules.
- `extension/` — Manifest V3 Chrome extension with side panel + content script that badges Fact Scores, suppresses duplicates/noise, and translates posts inline across Threads, Facebook, Instagram, X, Bluesky, Mastodon, and Reddit.
- `scripts/` — Pure-Python extension PNG icon generator.
- `tests/` — Node structural validation tests + Python unit/integration suite (`backend/tests/test_pipeline.py`).

## Quick Start

### 1. Run the Backend + Web Dashboard
```bash
cd backend
python3 -m uvicorn app.main:app --port 8000
```
Open `https://localhost:8000` in your browser.

### 2. Optional AI / Translation / Meta Graph Keys
Copy `.env.example` to `.env` (or enter keys directly in the dashboard's **Keys & Meta API** dialog):
- `GEMINI_API_KEY` — Enables Gemini 2.5 Flash fact-checking & translation
- `OPENAI_API_KEY` — Enables GPT-4o-mini fact-checking & translation
- `GOOGLE_TRANSLATE_API_KEY` — Enables Google Cloud Translation v2
- `META_ACCESS_TOKEN` — Connects your live Meta Threads Graph API feed

### 3. Configure Social Account OAuth

Copy `.env.example` to `.env`, create official developer apps, and set:

- `PUBLIC_BASE_URL=https://127.0.0.1:8000`
- `X_CLIENT_ID` and optional `X_CLIENT_SECRET`
- `META_APP_ID` and `META_APP_SECRET`

Configure these callback URLs in the provider developer consoles:

- X: `https://127.0.0.1:8000/api/oauth/x/callback`
- Meta (Facebook, Threads, Instagram): `https://127.0.0.1:8000/api/oauth/meta/callback`

Open **Profile Settings → Connected Social Accounts** and choose Connect. OAuth credentials stay on the server; the browser never receives passwords or secrets. Restart the app after changing `.env`.

### 4. Load the Companion Chrome Extension
1. Open `chrome://extensions` and enable **Developer mode**.
2. Click **Load unpacked** and select `/Users/sugu/git/social-meta-app/extension`.
3. Visit Threads, Facebook, Instagram, X, Bluesky, Mastodon, or Reddit and click the Samvad icon to open the Side Panel.

## Running Tests
```bash
python3 -m unittest discover -s backend/tests -v
node --test tests/extension_check.mjs
```
