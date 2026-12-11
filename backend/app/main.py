from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict

from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.schemas import (
    AIConfig,
    CommunityNoteRequest,
    ComposeRequest,
    FeedRequest,
    FeedResponse,
    FollowRequest,
    RawPost,
    TranslateRequest,
    TranslateResponse,
    ViewPostRequest,
)
from app.services.connectors import get_curated_demo_posts
from app.services.dedup import canonicalize_text, deduplicate_posts
from app.services.fact_scorer import score_factuality_deterministic
from app.services.noise_filter import evaluate_noise
from app.services.oauth import (
    account_status,
    connect_bluesky_session,
    create_authorization,
    create_mastodon_authorization,
    disconnect,
    exchange_authorization,
    save_direct_token,
)
from app.services.pipeline import process_feed
from app.services.store import (
    add_community_note,
    create_user_post,
    endorse_post,
    get_oauth_app_config,
    ingest_synced_posts,
    init_db,
    list_user_posts,
    record_post_view,
    save_oauth_app_config,
    toggle_bookmark,
    toggle_follow,
    wake_post,
)
from app.services.translator import SUPPORTED_LANGUAGES, translate_text

load_dotenv(override=True)

app = FastAPI(
    title="Samvad Social Meta API",
    description=(
        "Cross-platform social meta-aggregator that extracts original non-duplicate content, "
        "filters noisy engagement-bait/spam, assigns inbuilt fact scores, and natively translates content."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health() -> Dict[str, object]:
    return {
        "status": "ok",
        "supported_languages": SUPPORTED_LANGUAGES,
        "configured_engines": {
            "gemini": bool(os.getenv("GEMINI_API_KEY")),
            "grok": bool(os.getenv("XAI_API_KEY")),
            "openai": bool(os.getenv("OPENAI_API_KEY")),
            "google_translate": bool(os.getenv("GOOGLE_TRANSLATE_API_KEY")),
            "meta_graph": bool(os.getenv("META_ACCESS_TOKEN")),
        },
    }


class IngestFeedRequest(BaseModel):
    posts: list[RawPost]


@app.post("/api/feed/process", response_model=FeedResponse)
async def api_process_feed(req: FeedRequest) -> FeedResponse:
    return await process_feed(req)


@app.post("/api/feed/ingest")
async def api_ingest_feed(req: IngestFeedRequest) -> Dict[str, int]:
    saved = ingest_synced_posts(req.posts)
    return {"ingested": saved}


@app.post("/api/translate", response_model=TranslateResponse)
async def api_translate(req: TranslateRequest) -> TranslateResponse:
    translated, src_lang, is_tr, engine = await translate_text(
        text=req.text,
        target_language=req.target_language,
        source_language=req.source_language,
        ai_config=req.ai_config,
    )
    return TranslateResponse(
        original_text=req.text,
        translated_text=translated,
        detected_language=src_lang,
        target_language=req.target_language,
        is_translated=is_tr,
        engine=engine,
    )


@app.post("/api/settings/status")
async def api_settings_status(cfg: AIConfig) -> Dict[str, bool]:
    return {
        "gemini_ready": bool(cfg.gemini_api_key or os.getenv("GEMINI_API_KEY")),
        "grok_ready": bool(cfg.xai_api_key or os.getenv("XAI_API_KEY")),
        "openai_ready": bool(cfg.openai_api_key or os.getenv("OPENAI_API_KEY")),
        "google_translate_ready": bool(cfg.google_translate_api_key or os.getenv("GOOGLE_TRANSLATE_API_KEY")),
        "meta_graph_ready": bool(cfg.meta_access_token or os.getenv("META_ACCESS_TOKEN")),
    }


@app.on_event("startup")
def _startup_init() -> None:
    init_db()


@app.post("/api/posts/compose")
async def api_compose_post(req: ComposeRequest) -> Dict[str, Any]:
    text = req.text.strip()
    if len(text) < 8:
        raise HTTPException(status_code=422, detail="Post is too short; share an original insight or source.")

    urls = re.findall(r"https?://[^\s<>\"')]+", text)
    # Create candidate post (not persisted yet until originality & signal checks pass)
    from app.schemas import Platform, RawPost

    candidate = RawPost(
        id="compose-check",
        platform=Platform.MANUAL,
        author=req.author.strip() or "Samvad Member",
        author_handle=req.author_handle.strip() or "@member",
        author_verified=True,
        author_followers=1200,
        text=text,
        external_urls=urls,
    )
    canon = canonicalize_text(text)
    noise = evaluate_noise(candidate, canon)
    if noise.is_noise:
        raise HTTPException(
            status_code=422,
            detail=f"Filtered as noise ({noise.reason}). Remove engagement-bait or add substantive detail.",
        )

    existing = get_curated_demo_posts() + list_user_posts()
    _, suppressed = deduplicate_posts(existing + [candidate])
    if any(item.id == "compose-check" for item in suppressed):
        raise HTTPException(
            status_code=409,
            detail="Duplicate content detected: an identical or near-identical post already exists in the feed.",
        )

    saved = create_user_post(
        author=req.author,
        author_handle=req.author_handle,
        text=text,
        external_urls=urls,
        image_url=req.image_url,
    )
    fact_score, fact_tier, fact_summary, _, _ = score_factuality_deterministic(saved, canon, urls, 0)
    translated, src_lang, is_tr, engine = await translate_text(canon, target_language=req.target_language)
    return {
        "created": True,
        "post_id": saved.id,
        "fact_score": fact_score,
        "fact_tier": fact_tier,
        "fact_summary": fact_summary,
        "signal_score": noise.signal_score,
        "detected_language": src_lang,
        "translated_text": translated if is_tr else saved.text,
        "translation_engine": engine,
    }


@app.post("/api/posts/{post_id}/bookmark")
async def api_toggle_bookmark(post_id: str) -> Dict[str, Any]:
    return {"post_id": post_id, "bookmarked": toggle_bookmark(post_id)}


@app.post("/api/posts/{post_id}/endorse")
async def api_endorse_post(post_id: str) -> Dict[str, Any]:
    return {"post_id": post_id, "endorsements": endorse_post(post_id)}


@app.post("/api/posts/{post_id}/notes")
async def api_add_community_note(post_id: str, req: CommunityNoteRequest) -> Dict[str, Any]:
    if len(req.note_text.strip()) < 8:
        raise HTTPException(status_code=422, detail="Community note must be at least 8 characters.")
    note = add_community_note(
        post_id=post_id,
        author=req.author,
        note_text=req.note_text,
        source_url=req.source_url,
    )
    return {"created": True, "note": note}


@app.post("/api/authors/follow")
async def api_follow_author(req: FollowRequest) -> Dict[str, Any]:
    return {"author_handle": req.author_handle, "following": toggle_follow(req.author_handle)}


@app.post("/api/posts/{post_id}/view")
async def api_record_post_view(post_id: str, req: ViewPostRequest) -> Dict[str, Any]:
    return record_post_view(post_id, req.session_id)


@app.post("/api/posts/{post_id}/wake")
async def api_wake_post(post_id: str) -> Dict[str, Any]:
    return {"post_id": post_id, "woken": wake_post(post_id)}


@app.get("/api/account/status")
async def api_account_status() -> Dict[str, object]:
    return account_status()


@app.get("/api/oauth/status")
async def oauth_status() -> Dict[str, object]:
    return account_status()


class TokenConnectRequest(BaseModel):
    access_token: str
    account: str = "connected"
    instance: str = ""


class BlueskyConnectRequest(BaseModel):
    identifier: str
    app_password: str


def _oauth_popup_response(provider: str, ok: bool, detail: str = "") -> HTMLResponse:
    status_key = "oauth" if ok else "oauth_error"
    status_val = f"{provider}_connected" if ok else f"{provider}_failed"
    msg = detail or ("Connected! You can close this window." if ok else "Authentication failed.")
    html_doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Samvad Auth</title></head>
<body style="font-family:system-ui,sans-serif;padding:24px;text-align:center;">
<p>{msg}</p>
<script>
try {{
  if (window.opener) {{
    window.opener.postMessage({{ type: "samvad_oauth_done", provider: "{provider}", ok: {str(ok).lower()} }}, "*");
    window.close();
  }} else {{
    window.location.replace("/?{status_key}={status_val}");
  }}
}} catch (e) {{
  window.location.replace("/?{status_key}={status_val}");
}}
</script></body></html>"""
    return HTMLResponse(html_doc)


def _oauth_setup_popup_html(provider: str, reason: str) -> HTMLResponse:
    safe_prov = re.sub(r"[^a-z]", "", provider.lower())
    base = os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    cb_provider = "meta" if safe_prov in {"facebook", "instagram", "meta"} else safe_prov
    callback_url = f"{base}/api/oauth/{cb_provider}/callback"
    doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Connect {safe_prov.title()} · Samvad</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:460px;margin:24px auto;padding:0 16px;line-height:1.5;color:#0f172a;background:#f8fafc;}}
@media(prefers-color-scheme:dark){{body{{color:#f1f5f9;background:#0b101b;}}input,button{{background:#131b2c;color:#f1f5f9;border-color:#334155;}}}}
.card{{border:1px solid #cbd5e1;border-radius:12px;padding:18px;margin-bottom:16px;}}
label{{display:block;font-size:13px;font-weight:600;margin:10px 0 4px;}}
input{{width:100%;box-sizing:border-box;padding:8px 10px;border:1px solid #94a3b8;border-radius:8px;}}
button{{margin-top:12px;width:100%;padding:10px;border:0;border-radius:8px;background:#1d4ed8;color:#fff;font-weight:700;cursor:pointer;}}
code{{font-size:12px;word-break:break-all;}}
</style></head>
<body>
  <div class="card">
    <h2 style="margin:0 0 6px;">Login to {safe_prov.title()}</h2>
    <p style="margin:0 0 10px;font-size:13px;opacity:.8;">{reason}. Enter your App Client ID &amp; Secret once to redirect straight to {safe_prov.title()} login and secure a long-lived token (callback: <code>{callback_url}</code>).</p>
    <form method="post" action="/api/oauth/{safe_prov}/app-config">
      <label for="cid">{"OAuth 2.0 Client ID (under Keys & Tokens → OAuth 2.0, NOT Consumer API Key)" if safe_prov == "x" else "Client / App ID"}</label>
      <input id="cid" name="client_id" required placeholder="{"OAuth 2.0 Client ID" if safe_prov == "x" else "App ID"}">
      <label for="csec">{"OAuth 2.0 Client Secret" if safe_prov == "x" else "Client / App Secret"}</label>
      <input id="csec" name="client_secret" type="password" placeholder="App Secret">
      <label for="ruri">Redirect / Callback URI (must match Developer Portal exactly)</label>
      <input id="ruri" name="redirect_uri" value="{callback_url}">
      <button type="submit">Continue to {safe_prov.title()} Login →</button>
    </form>
  </div>
  <div class="card">
    <h3 style="margin:0 0 6px;font-size:15px;">Or save a long-lived user token directly</h3>
    <form id="tok-form">
      <label for="tok">Access Token</label>
      <input id="tok" type="password" required placeholder="Paste personal user token...">
      <button type="submit">Save Long-Lived Token</button>
    </form>
    <p id="tok-msg" style="font-size:13px;margin:8px 0 0;"></p>
  </div>
<script>
document.getElementById('tok-form').addEventListener('submit', async (e) => {{
  e.preventDefault();
  const r = await fetch('/api/oauth/{safe_prov}/token', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{access_token: document.getElementById('tok').value.trim(), account: '{safe_prov}-user'}})
  }});
  const msg = document.getElementById('tok-msg');
  if (!r.ok) {{ msg.textContent = 'Failed to save token.'; return; }}
  if (window.opener) {{
    window.opener.postMessage({{type:'samvad_oauth_done', provider:'{safe_prov}', ok:true}}, window.location.origin);
    window.close();
  }} else {{
    msg.textContent = 'Saved! You can close this tab.';
  }}
}});
</script></body></html>"""
    return HTMLResponse(doc)


@app.get("/api/oauth/mastodon/connect")
async def oauth_mastodon_connect(request: Request, instance: str = "mastodon.social"):
    try:
        req_base = f"{request.url.scheme}://{request.url.netloc}"
        authorization_url, _ = await create_mastodon_authorization(instance, base_url=req_base)
        return RedirectResponse(authorization_url, status_code=302)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/oauth/{provider}/app-config")
async def oauth_set_app_config(
    request: Request,
    provider: str,
    client_id: str = Form(...),
    client_secret: str = Form(""),
    redirect_uri: str = Form(""),
):
    cid = client_id.strip()
    csec = client_secret.strip()
    if provider == "x":
        os.environ["X_CLIENT_ID"] = cid
        if csec:
            os.environ["X_CLIENT_SECRET"] = csec
        save_oauth_app_config("x", client_id=cid, client_secret=csec, redirect_uri=redirect_uri.strip())
    elif provider == "threads":
        os.environ["THREADS_APP_ID"] = cid
        if csec:
            os.environ["THREADS_APP_SECRET"] = csec
        save_oauth_app_config("threads", client_id=cid, client_secret=csec, redirect_uri=redirect_uri.strip())
    elif provider in {"meta", "facebook", "instagram"}:
        os.environ["META_APP_ID"] = cid
        if csec:
            os.environ["META_APP_SECRET"] = csec
        save_oauth_app_config("meta", client_id=cid, client_secret=csec, redirect_uri=redirect_uri.strip())
    else:
        raise HTTPException(status_code=400, detail="Unsupported provider")
    req_base = f"{request.url.scheme}://{request.url.netloc}"
    authorization_url, _ = create_authorization(
        provider,
        base_url=req_base if provider == "x" else None,
        redirect_uri_override=redirect_uri.strip() or None,
    )
    return RedirectResponse(authorization_url, status_code=302)


@app.get("/api/oauth/{provider}/connect")
async def oauth_connect(request: Request, provider: str):
    try:
        req_base = f"{request.url.scheme}://{request.url.netloc}"
        base_override = req_base if "localhost" in request.url.netloc else None
        authorization_url, _ = create_authorization(provider, base_url=base_override)
        return RedirectResponse(authorization_url, status_code=302)
    except ValueError as exc:
        return _oauth_setup_popup_html(provider, str(exc))


@app.post("/api/oauth/bluesky/session")
async def oauth_bluesky_session(req: BlueskyConnectRequest) -> Dict[str, object]:
    try:
        return await connect_bluesky_session(req.identifier, req.app_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/oauth/{provider}/token")
async def oauth_save_token(provider: str, req: TokenConnectRequest) -> Dict[str, object]:
    if provider not in {"x", "facebook", "threads", "instagram", "meta", "mastodon", "bluesky"}:
        raise HTTPException(status_code=400, detail="Unsupported provider")
    try:
        return save_direct_token(provider, req.access_token, account=req.account, instance=req.instance)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/oauth/x/callback")
async def oauth_x_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return _oauth_popup_response("x", False, "X authorization denied.")
    try:
        await exchange_authorization("x", code, state)
        return _oauth_popup_response("x", True, "X connected!")
    except ValueError:
        return _oauth_popup_response("x", False, "X OAuth exchange failed.")


@app.get("/api/oauth/meta/callback")
async def oauth_meta_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return _oauth_popup_response("meta", False, "Meta authorization denied.")
    try:
        await exchange_authorization("meta", code, state)
        return _oauth_popup_response("meta", True, "Meta connected!")
    except ValueError:
        return _oauth_popup_response("meta", False, "Meta OAuth exchange failed.")


@app.get("/api/oauth/threads/callback")
async def oauth_threads_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return _oauth_popup_response("threads", False, "Threads authorization denied.")
    try:
        await exchange_authorization("threads", code, state)
        return _oauth_popup_response("threads", True, "Threads connected!")
    except ValueError:
        return _oauth_popup_response("threads", False, "Threads OAuth exchange failed.")


@app.get("/api/oauth/mastodon/callback")
async def oauth_mastodon_callback(code: str = "", state: str = "", error: str = ""):
    if error:
        return _oauth_popup_response("mastodon", False, "Mastodon authorization denied.")
    try:
        await exchange_authorization("mastodon", code, state)
        return _oauth_popup_response("mastodon", True, "Mastodon connected!")
    except ValueError:
        return _oauth_popup_response("mastodon", False, "Mastodon OAuth exchange failed.")


@app.get("/api/connectors/status")
async def api_connectors_status() -> Dict[str, object]:
    oauth = account_status()
    has_meta_token = bool(os.getenv("META_ACCESS_TOKEN"))
    has_x_token = bool(os.getenv("X_BEARER_TOKEN")) or bool(oauth.get("x", {}).get("connected"))
    return {
        "public_base_url": os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
        "bluesky": {
            "mode": "public+session",
            "ready": True,
            "connected": bool(oauth.get("bluesky", {}).get("connected")),
            "oauth_configured": True,
        },
        "mastodon": {
            "mode": "public+dynamic-oauth",
            "ready": True,
            "connected": bool(oauth.get("mastodon", {}).get("connected")),
            "oauth_configured": True,
        },
        "reddit": {"mode": "public-json+atom-fallback", "ready": True, "oauth_configured": True},
        "rss": {"mode": "public-rss+atom", "ready": True, "oauth_configured": True},
        "threads": {
            "mode": "oauth-or-token",
            "ready": has_meta_token or bool(oauth.get("threads", {}).get("connected")),
            "connected": bool(oauth.get("threads", {}).get("connected")),
            "oauth_configured": bool(os.getenv("THREADS_APP_ID") or os.getenv("META_APP_ID") or get_oauth_app_config("threads")),
        },
        "facebook": {
            "mode": "oauth-or-token",
            "ready": has_meta_token or bool(oauth.get("facebook", {}).get("connected")),
            "connected": bool(oauth.get("facebook", {}).get("connected")),
            "oauth_configured": bool(os.getenv("META_APP_ID") or get_oauth_app_config("meta")),
        },
        "instagram": {
            "mode": "oauth-or-token",
            "ready": has_meta_token or bool(oauth.get("instagram", {}).get("connected")),
            "connected": bool(oauth.get("instagram", {}).get("connected")),
            "oauth_configured": bool(os.getenv("META_APP_ID") or get_oauth_app_config("meta")),
        },
        "x": {
            "mode": "oauth-or-bearer",
            "ready": has_x_token,
            "connected": bool(oauth.get("x", {}).get("connected")),
            "oauth_configured": bool(os.getenv("X_CLIENT_ID") or get_oauth_app_config("x")),
        },
    }


@app.post("/api/oauth/{provider}/disconnect")
async def oauth_disconnect(provider: str) -> Dict[str, bool]:
    disconnect(provider)
    if provider == "meta":
        disconnect("facebook")
        disconnect("threads")
        disconnect("instagram")
    return {"disconnected": True}


FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
if FRONTEND_DIR.exists():
    @app.middleware("http")
    async def disable_static_cache(request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR)), name="assets")

    @app.get("/")
    async def serve_index():
        return FileResponse(str(FRONTEND_DIR / "index.html"))
