# Samvad Project Instructions (`AGENTS.md`)

## 1. Local-First Verification (Mandatory Before Any Push)
- Always run local checks and verify on `http://127.0.0.1:8000/` before suggesting or running `git push` or a Railway deploy:
  - Backend suite: `cd backend && ../.venv/bin/python -m unittest discover -s tests -v`
  - Frontend & extension checks: `node --check frontend/app-native.js && node --check frontend/connector-sdk.js && node --check extension/content/content.js && node tests/extension_check.mjs`
- Do not push or deploy unverified edits to `https://sam-vaad.online/`.

## 2. Content Integrity & Media Quality Guardrails
- **No unverified limits:** Keep automatic source/batch throttling disabled by default (`flood_limit: false`) unless explicitly enabled by user or admin.
- **Original media quality:** Retain native media resolution and uncropped framing (`object-fit: contain`), deduplicate multi-resolution CDN image variants (`canonical_image_key` / `image_resolution_score`), and never reject media posts for short captions.

## 3. Antigravity Token & Quota Efficiency
- Use lightweight/fast models (**Gemini 4 Hydrogen** or **Orchestrator**) with `Low`/`Medium` thinking for routine edits, styling, and deploy verification; reserve **Neon**/**Carbon** (`High`/`Extra`) for complex architecture or root-cause debugging.
- Validate logic first with fast local `unittest` / `TestClient` runs (`~3s`); keep browser subagents (`flash`) targeted to visual/DOM verification.
- Start a fresh thread for new topics or run `/compact` when context grows; disable unused MCP servers/plugins.

## 4. Deployment & Runtime Stack Efficiency (Railway + LLMs)
- Batch locally verified changes before committing to `main` to avoid redundant Railpack builds.
- Keep external LLM calls (`XAI_API_KEY` / `GEMINI_API_KEY` / `OPENAI_API_KEY`) cached or on-demand—never fire uncached LLM calls inside background auto-refresh loops (`Auto` polling).
- Keep polling intervals and upstream feed caches conservative (prefer >=60s poll / >=180s RSS & SDK cache TTLs where freshness permits) and consider Railway App Sleeping when idle to minimize memory (`~72%` of stack cost) and egress (`~20%`).
- Never log, print, or commit API keys, OAuth secrets, or tokens.

## 5. Project Memory Map
- For full architectural inventory, product preferences, Railway/DNS/OAuth runbook, historical lessons learned, and open backlog (synthesized from archived Samvad sessions), read `docs/MEMORY_MAP.md`.
- Keep `docs/MEMORY_MAP.md` updated when making major architectural, deployment, or guardrail changes (never write secrets or tokens into it).
