from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.schemas import (
    AIConfig,
    ArticleExtractRequest,
    ArticleExtractResponse,
    CommunityNoteRequest,
    ComposeRequest,
    ConnectorFetchRequest,
    ConnectorFetchResponse,
    ConnectorResolveRequest,
    ConnectorResolveResponse,
    DigestRequest,
    DigestResponse,
    FeedRequest,
    FeedResponse,
    FollowRequest,
    RawPost,
    TranslateRequest,
    TranslateResponse,
    ViewPostRequest,
)
from app.services.admin import (
    ADMIN_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    admin_password_source,
    apply_admin_config_updates,
    bootstrap_admin_password,
    create_session_token,
    get_admin_config_snapshot,
    hydrate_env_from_store,
    is_admin_configured,
    is_local_host,
    test_ai_engine,
    update_admin_password,
    verify_admin_password,
    verify_session_token,
)
from app.services.connectors import (
    get_curated_demo_posts,
    get_global_content_sites,
    resolve_connector_source,
)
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
from app.services.digest import build_signal_digest
from app.services.pipeline import process_feed
from app.services.reader import fetch_and_extract_article, fetch_public_text_resource
from app.services.store import (
    add_community_note,
    clear_llm_caches,
    create_user_post,
    delete_oauth_app_config,
    endorse_post,
    get_oauth_app_config,
    hide_post,
    ingest_synced_posts,
    init_db,
    list_user_posts,
    record_post_view,
    reset_stale_flood_lockouts_once,
    save_oauth_app_config,
    toggle_bookmark,
    toggle_follow,
    unhide_post,
    wake_post,
)
from app.services.translator import SUPPORTED_LANGUAGES, _TRANSLATION_CACHE, translate_text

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
app.add_middleware(GZipMiddleware, minimum_size=1000)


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


@app.post("/api/articles/extract", response_model=ArticleExtractResponse)
async def api_extract_article(req: ArticleExtractRequest) -> ArticleExtractResponse:
    try:
        result = await fetch_and_extract_article(
            url=req.url,
            target_language=req.target_language,
            ai_config=req.ai_config,
        )
        return ArticleExtractResponse(**result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not extract article: {exc}") from exc


@app.post("/api/feed/digest", response_model=DigestResponse)
async def api_feed_digest(req: DigestRequest) -> DigestResponse:
    result = await build_signal_digest(
        posts=req.posts,
        stats=req.stats,
        target_language=req.target_language,
        ai_config=req.ai_config,
    )
    return DigestResponse(**result)


@app.post("/api/connectors/fetch", response_model=ConnectorFetchResponse)
async def api_connectors_proxy_fetch(req: ConnectorFetchRequest) -> ConnectorFetchResponse:
    try:
        final_url, ctype, body = await fetch_public_text_resource(req.url, allow_json=True)
        return ConnectorFetchResponse(url=final_url, content_type=ctype, body=body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Connector fetch failed: {exc}") from exc


@app.post("/api/connectors/resolve", response_model=ConnectorResolveResponse)
async def api_connectors_resolve(req: ConnectorResolveRequest) -> ConnectorResolveResponse:
    try:
        resolved = await resolve_connector_source(req.input, kind=req.kind)
        return ConnectorResolveResponse(**resolved)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not resolve source: {exc}") from exc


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
    reset_stale_flood_lockouts_once()
    hydrate_env_from_store()


@app.post("/api/posts/compose")
async def api_compose_post(req: ComposeRequest) -> Dict[str, Any]:
    body_text = req.text.strip()
    headline = (req.headline or "").strip()[:140]
    text = f"{headline}\n\n{body_text}" if headline and not body_text.startswith(headline) else body_text
    if len(text) < 8:
        raise HTTPException(status_code=422, detail="Post is too short; share an original insight or source.")

    urls: List[str] = []
    source_url = (req.source_url or "").strip()
    if source_url:
        if not re.match(r"^https?://[^\s<>\"')]+$", source_url, re.IGNORECASE):
            raise HTTPException(status_code=422, detail="Source URL must start with http:// or https://.")
        urls.append(source_url)

    thread_parts = [p.strip() for p in (req.thread_parts or []) if p and p.strip()][:6]
    quoted_text = (req.quoted_text or "").strip()[:500] or None
    topic = (req.topic or "").strip().lstrip("#")[:36] or None
    notes_policy = (req.notes_policy or "").strip().lower() or None
    language = (req.language or "").strip() or None

    url_sources = [text] + ([quoted_text] if quoted_text else []) + thread_parts
    for blob in url_sources:
        for u in re.findall(r"https?://[^\s<>\"')]+", blob):
            if u not in urls:
                urls.append(u)

    # Create candidate post (not persisted yet until originality & signal checks pass)
    from app.schemas import Platform, RawPost

    candidate = RawPost(
        id="compose-check",
        platform=Platform.MANUAL,
        author=req.author.strip() or "Samvad Member",
        author_handle=req.author_handle.strip() or "@member",
        author_verified=False,
        author_followers=0,
        text=text,
        quoted_text=quoted_text,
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
        images=req.images,
        quoted_text=quoted_text,
        topic=topic,
        thread_parts=thread_parts,
        notes_policy=notes_policy,
        language=language,
    )
    fact_score, fact_tier, fact_summary, _, _ = score_factuality_deterministic(saved, canon, urls, 0)
    translated, src_lang, is_tr, engine = await translate_text(
        canon, target_language=req.target_language, source_language=language
    )
    return {
        "created": True,
        "post_id": saved.id,
        "fact_score": fact_score,
        "fact_tier": fact_tier,
        "fact_summary": fact_summary,
        "fact_grounded": False,
        "signal_score": noise.signal_score,
        "detected_language": src_lang,
        "translated_text": translated if is_tr else saved.text,
        "translation_engine": engine,
        "topic": topic,
        "thread_count": len(thread_parts),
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


@app.post("/api/posts/{post_id}/hide")
async def api_hide_post(post_id: str) -> Dict[str, Any]:
    return hide_post(post_id)


@app.delete("/api/posts/{post_id}/hide")
async def api_unhide_post(post_id: str) -> Dict[str, Any]:
    return {"post_id": post_id, "unhidden": unhide_post(post_id)}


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
    safe_msg_html = html.escape(msg)
    payload_json = json.dumps({"type": "samvad_oauth_done", "provider": provider, "ok": bool(ok), "detail": msg})
    close_stmt = "window.close();" if ok else ""
    close_btn_html = "" if ok else '<p style="margin-top:16px;"><button id="close-btn" type="button" style="padding:8px 20px;border-radius:999px;border:1px solid #cbd5e1;background:#fff;cursor:pointer;font-weight:600;">Close</button></p>'
    html_doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Samvad Auth</title></head>
<body style="font-family:system-ui,sans-serif;padding:24px;max-width:440px;margin:28px auto;text-align:center;line-height:1.5;">
<p>{safe_msg_html}</p>
{close_btn_html}
<script>
const btn = document.getElementById("close-btn");
if (btn) btn.addEventListener("click", () => window.close());
try {{
  if (window.opener) {{
    window.opener.postMessage({payload_json}, "*");
    {close_stmt}
  }} else if ({str(ok).lower()}) {{
    window.location.replace("/?{status_key}={status_val}");
  }}
}} catch (e) {{
  if ({str(ok).lower()}) window.location.replace("/?{status_key}={status_val}");
}}
</script></body></html>"""
    return HTMLResponse(html_doc)


def _oauth_setup_popup_html(provider: str, reason: str) -> HTMLResponse:
    safe_prov = re.sub(r"[^a-z]", "", provider.lower())
    label = "X" if safe_prov == "x" else safe_prov.title()
    doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Connect {label} · Samvad</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:420px;margin:40px auto;padding:0 16px;line-height:1.5;color:#0f172a;background:#f8fafc;}}
@media(prefers-color-scheme:dark){{body{{color:#f1f5f9;background:#0b101b;}}.card{{border-color:#2c3a57;background:#131b2c;}}}}
.card{{border:1px solid #cbd5e1;border-radius:14px;padding:22px;background:#fff;text-align:center;}}
button{{margin-top:14px;padding:9px 22px;border:0;border-radius:999px;background:#1d4ed8;color:#fff;font-weight:600;cursor:pointer;}}
</style></head>
<body>
  <div class="card">
    <h2 style="margin:0 0 8px;">{label} isn't available yet</h2>
    <p style="margin:0;font-size:14px;opacity:.78;">{label} sign-in hasn't been enabled on this Samvad server yet. Check back soon.</p>
    <button type="button" id="close-btn">Close</button>
  </div>
<script>
document.getElementById('close-btn').addEventListener('click', () => window.close());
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
    public_base = os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000")
    if "localhost" not in public_base and "127.0.0.1" not in public_base:
        raise HTTPException(status_code=403, detail="OAuth app configuration is managed via server environment variables.")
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
async def oauth_x_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error:
        reason = f"X authorization denied: {error_description or error}"
        return _oauth_popup_response("x", False, reason)
    try:
        await exchange_authorization("x", code, state)
        return _oauth_popup_response("x", True, "X connected!")
    except ValueError as exc:
        return _oauth_popup_response("x", False, str(exc) or "X OAuth exchange failed.")


@app.get("/api/oauth/meta/callback")
async def oauth_meta_callback(
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
    error_message: str = "",
):
    if error:
        reason = f"Meta authorization failed: {error_description or error_message or error}"
        return _oauth_popup_response("meta", False, reason)
    try:
        await exchange_authorization("meta", code, state)
        return _oauth_popup_response("meta", True, "Meta connected!")
    except ValueError as exc:
        return _oauth_popup_response("meta", False, str(exc) or "Meta OAuth exchange failed.")


@app.get("/api/oauth/threads/callback")
async def oauth_threads_callback(
    code: str = "",
    state: str = "",
    error: str = "",
    error_description: str = "",
    error_message: str = "",
):
    if error:
        reason = f"Threads authorization failed: {error_description or error_message or error}"
        return _oauth_popup_response("threads", False, reason)
    try:
        await exchange_authorization("threads", code, state)
        return _oauth_popup_response("threads", True, "Threads connected!")
    except ValueError as exc:
        return _oauth_popup_response("threads", False, str(exc) or "Threads OAuth exchange failed.")


@app.get("/api/oauth/mastodon/callback")
async def oauth_mastodon_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error:
        reason = f"Mastodon authorization denied: {error_description or error}"
        return _oauth_popup_response("mastodon", False, reason)
    try:
        await exchange_authorization("mastodon", code, state)
        return _oauth_popup_response("mastodon", True, "Mastodon connected!")
    except ValueError as exc:
        return _oauth_popup_response("mastodon", False, str(exc) or "Mastodon OAuth exchange failed.")


@app.get("/api/connectors/status")
async def api_connectors_status() -> Dict[str, object]:
    oauth = account_status()
    has_meta_token = bool(os.getenv("META_ACCESS_TOKEN"))
    has_x_token = bool(os.getenv("X_BEARER_TOKEN")) or bool(oauth.get("x", {}).get("connected"))
    global_sites = get_global_content_sites()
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
        "rss": {
            "mode": "public-rss+atom",
            "ready": True,
            "oauth_configured": True,
            "site_count": len(global_sites),
        },
        "youtube": {"mode": "sdk-atom+handle-resolver", "ready": True, "oauth_configured": True},
        "substack": {"mode": "sdk-rss+slug-resolver", "ready": True, "oauth_configured": True},
        "podcast": {"mode": "sdk-audio-rss+apple-lookup", "ready": True, "oauth_configured": True},
        "tiktok": {"mode": "extension-sync+synced-feed", "ready": True, "oauth_configured": True},
        "global_sites": global_sites,
        "meta": {
            "mode": "oauth-or-token",
            "ready": has_meta_token or any(
                bool(oauth.get(p, {}).get("connected")) for p in ("meta", "facebook", "instagram", "threads")
            ),
            "connected": any(
                bool(oauth.get(p, {}).get("connected")) for p in ("meta", "facebook", "instagram", "threads")
            ),
            "oauth_configured": bool(os.getenv("META_APP_ID") or get_oauth_app_config("meta")),
            "threads_oauth_configured": bool(os.getenv("THREADS_APP_ID") or get_oauth_app_config("threads")),
        },
        "threads": {
            "mode": "oauth-or-token",
            "ready": has_meta_token or bool(oauth.get("threads", {}).get("connected")),
            "connected": bool(oauth.get("threads", {}).get("connected")),
            "oauth_configured": bool(os.getenv("THREADS_APP_ID") or get_oauth_app_config("threads")),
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


# ---------------------------------------------------------------------------
# Admin Module API (App-level configuration & key verification)
# ---------------------------------------------------------------------------

class AdminLoginRequest(BaseModel):
    password: str


class AdminPasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


class AdminConfigUpdateRequest(BaseModel):
    values: Dict[str, Optional[str]] = Field(default_factory=dict)
    clear: List[str] = Field(default_factory=list)


class AdminTestAIRequest(BaseModel):
    provider: str


def _request_host(request: Request) -> str:
    return (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc or "").strip()


def _request_is_https(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    return proto == "https"


def _is_admin_authenticated(request: Request) -> bool:
    cookie_tok = request.cookies.get(ADMIN_COOKIE_NAME)
    if verify_session_token(cookie_tok):
        return True
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        if verify_admin_password(auth_header[7:].strip()):
            return True
    token_header = request.headers.get("x-admin-token", "")
    if token_header and verify_admin_password(token_header):
        return True
    return False


def _require_admin(request: Request) -> None:
    if not _is_admin_authenticated(request):
        raise HTTPException(status_code=401, detail="Admin authentication required.")


def _set_admin_cookie(response: Response, request: Request) -> None:
    token = create_session_token()
    response.set_cookie(
        key=ADMIN_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_request_is_https(request),
        path="/",
    )


@app.get("/api/admin/status")
async def api_admin_status(request: Request) -> Dict[str, object]:
    configured = is_admin_configured()
    local = is_local_host(_request_host(request))
    return {
        "authenticated": _is_admin_authenticated(request),
        "configured": configured,
        "needs_setup": not configured,
        "allow_bootstrap": (not configured) and local,
        "password_source": admin_password_source(),
        "is_local": local,
    }


@app.post("/api/admin/bootstrap")
async def api_admin_bootstrap(req: AdminLoginRequest, request: Request, response: Response) -> Dict[str, object]:
    if is_admin_configured():
        raise HTTPException(status_code=400, detail="Admin password is already configured.")
    if not is_local_host(_request_host(request)):
        raise HTTPException(
            status_code=403,
            detail="Initial setup via UI is only allowed on localhost. Set ADMIN_PASSWORD in your deployment environment variables.",
        )
    try:
        bootstrap_admin_password(req.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    _set_admin_cookie(response, request)
    return {"authenticated": True, "configured": True}


@app.post("/api/admin/login")
async def api_admin_login(req: AdminLoginRequest, request: Request, response: Response) -> Dict[str, object]:
    if not is_admin_configured():
        raise HTTPException(status_code=400, detail="Admin password is not configured yet.")
    if not verify_admin_password(req.password):
        raise HTTPException(status_code=401, detail="Invalid admin password.")
    _set_admin_cookie(response, request)
    return {"authenticated": True}


@app.post("/api/admin/logout")
async def api_admin_logout(response: Response) -> Dict[str, bool]:
    response.delete_cookie(key=ADMIN_COOKIE_NAME, path="/")
    return {"authenticated": False}


@app.post("/api/admin/password")
async def api_admin_change_password(req: AdminPasswordChangeRequest, request: Request) -> Dict[str, bool]:
    _require_admin(request)
    try:
        update_admin_password(req.current_password, req.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"updated": True}


@app.get("/api/admin/config")
async def api_admin_get_config(request: Request) -> Dict[str, Any]:
    _require_admin(request)
    req_base = f"{'https' if _request_is_https(request) else request.url.scheme}://{_request_host(request)}"
    snapshot = get_admin_config_snapshot(request_base_url=req_base)
    snapshot["connectors"] = await api_connectors_status()
    return snapshot


@app.post("/api/admin/config")
async def api_admin_update_config(req: AdminConfigUpdateRequest, request: Request) -> Dict[str, Any]:
    _require_admin(request)
    updated, cleared = apply_admin_config_updates(req.values, req.clear)

    ai_keys = {"XAI_API_KEY", "GROK_MODEL", "GEMINI_API_KEY", "OPENAI_API_KEY", "GOOGLE_TRANSLATE_API_KEY"}
    if ai_keys.intersection(updated) or ai_keys.intersection(cleared):
        _TRANSLATION_CACHE.clear()
        clear_llm_caches()

    if "THREADS_APP_ID" in cleared:
        delete_oauth_app_config("threads")
    if "META_APP_ID" in cleared:
        delete_oauth_app_config("meta")
    if "X_CLIENT_ID" in cleared:
        delete_oauth_app_config("x")

    req_base = f"{'https' if _request_is_https(request) else request.url.scheme}://{_request_host(request)}"
    snapshot = get_admin_config_snapshot(request_base_url=req_base)
    snapshot["connectors"] = await api_connectors_status()
    snapshot["updated_keys"] = updated
    snapshot["cleared_keys"] = cleared
    return snapshot


@app.post("/api/admin/test-ai")
async def api_admin_test_ai(req: AdminTestAIRequest, request: Request) -> Dict[str, Any]:
    _require_admin(request)
    return await test_ai_engine(req.provider)


FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
if FRONTEND_DIR.exists():
    @app.middleware("http")
    async def disable_static_cache(request, call_next):
        response = await call_next(request)
        if request.url.path in {"/", "/admin"} or request.url.path.startswith("/api/admin/"):
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/assets/") and response.status_code == 200:
            if request.query_params.get("v"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "public, max-age=3600"
        return response

    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR)), name="assets")

    @app.get("/")
    async def serve_index():
        return FileResponse(str(FRONTEND_DIR / "index.html"))

    @app.get("/admin")
    async def serve_admin():
        return FileResponse(str(FRONTEND_DIR / "admin.html"))
