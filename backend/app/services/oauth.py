from __future__ import annotations

import os
import secrets
import time
from base64 import urlsafe_b64encode
from hashlib import sha256
from typing import Any, Dict, Optional
from urllib.parse import quote, urlencode

import httpx

from app.services.store import (
    DEFAULT_USER_ID,
    delete_oauth_token,
    get_oauth_app_config,
    get_oauth_token_row,
    list_oauth_tokens,
    pop_oauth_state,
    save_oauth_state,
    upsert_oauth_token,
)

# Short-lived in-flight OAuth PKCE/CSRF state (backed by SQLite so --reload / restarts don't drop flows).
_PENDING: Dict[str, Dict[str, str]] = {}

LONG_LIVED_60D_SECONDS = 60 * 24 * 3600


def _store_pending(state: str, payload: Dict[str, str]) -> None:
    _PENDING[state] = payload
    try:
        save_oauth_state(state, payload, float(payload.get("expires", time.time() + 600)))
    except Exception:
        pass


def _pop_pending(state: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    item = _PENDING.pop(state, None)
    if item is not None:
        try:
            pop_oauth_state(state, now)
        except Exception:
            pass
        if float(item.get("expires", 0)) > now:
            return item
        return None
    try:
        return pop_oauth_state(state, now)
    except Exception:
        return None


def _extract_oauth_error(resp: httpx.Response, fallback: str) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or err.get("error_user_msg") or err.get("type")
                code = err.get("code")
                if msg:
                    return f"{fallback}: {msg}" + (f" (code {code})" if code else "")
            desc = body.get("error_description") or body.get("detail") or body.get("message")
            if desc:
                return f"{fallback}: {desc}"
            if isinstance(err, str) and err:
                return f"{fallback}: {err}"
    except Exception:
        pass
    snippet = (resp.text or "").strip()[:180]
    return f"{fallback} (HTTP {resp.status_code}{': ' + snippet if snippet else ''})"


def _cleanup() -> None:
    now = time.time()
    for state, value in list(_PENDING.items()):
        if now - float(value.get("expires", 0)) > 0:
            _PENDING.pop(state, None)


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _is_row_active(row: Dict[str, Any], now: float) -> bool:
    if not row.get("access_token"):
        return False
    exp = float(row.get("expires_at", 0) or 0.0)
    if exp == 0 or row.get("refresh_token"):
        return True
    return exp > now


def account_status(*, user_id: Optional[str] = DEFAULT_USER_ID) -> Dict[str, Dict[str, object]]:
    if user_id is None:
        return {}
    now = time.time()
    rows = list_oauth_tokens(user_id=user_id)
    result: Dict[str, Dict[str, object]] = {}
    for platform, data in rows.items():
        exp = float(data.get("expires_at", 0) or 0.0)
        has_refresh = bool(data.get("refresh_token"))
        connected = _is_row_active(data, now)
        long_lived = (exp == 0) or has_refresh or (exp - now > 7 * 86400)
        result[platform] = {
            "connected": connected,
            "account": data.get("account", ""),
            "token_kind": data.get("token_kind", "long_lived"),
            "expires_at": exp,
            "long_lived": long_lived,
        }
    return result


def get_token_record(platform: str, *, user_id: Optional[str] = DEFAULT_USER_ID) -> Optional[Dict[str, object]]:
    if user_id is None:
        return None
    row = get_oauth_token_row(platform, user_id=user_id)
    if not row:
        return None
    if not _is_row_active(row, time.time()):
        return None
    return row


def get_access_token(platform: str, *, user_id: Optional[str] = DEFAULT_USER_ID) -> Optional[str]:
    rec = get_token_record(platform, user_id=user_id)
    if not rec:
        return None
    return str(rec.get("access_token") or "") or None


async def ensure_fresh_access_token(platform: str, *, user_id: Optional[str] = DEFAULT_USER_ID) -> Optional[str]:
    """
    Return a valid access token for `platform`, transparently refreshing X, Bluesky,
    or Threads long-lived tokens before expiration.
    """
    if user_id is None:
        return None
    row = get_oauth_token_row(platform, user_id=user_id)
    if not row or not row.get("access_token"):
        return None

    now = time.time()
    exp = float(row.get("expires_at", 0) or 0.0)
    refresh_tok = str(row.get("refresh_token") or "")
    token_kind = str(row.get("token_kind") or "")

    # Non-expiring tokens (e.g. Mastodon, manual long-lived tokens)
    if exp == 0:
        return str(row["access_token"])

    # Refresh X OAuth2 token when < 5 min remaining
    if platform == "x" and refresh_tok and (exp - now < 300):
        client_id = os.getenv("X_CLIENT_ID", "")
        client_secret = os.getenv("X_CLIENT_SECRET", "")
        if client_id:
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    auth = (client_id, client_secret) if client_secret else None
                    resp = await client.post(
                        "https://api.twitter.com/2/oauth2/token",
                        auth=auth,
                        data={
                            "grant_type": "refresh_token",
                            "refresh_token": refresh_tok,
                            "client_id": client_id,
                        },
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    new_tok = data["access_token"]
                    new_ref = data.get("refresh_token") or refresh_tok
                    new_exp = now + int(data.get("expires_in", 7200))
                    upsert_oauth_token(
                        "x",
                        access_token=new_tok,
                        refresh_token=new_ref,
                        expires_at=new_exp,
                        account=str(row.get("account") or ""),
                        token_kind="auto_refresh_offline",
                        user_id=user_id,
                    )
                    return new_tok
            except Exception:
                pass

    # Refresh Bluesky ATProto accessJwt using long-lived refreshJwt
    if platform == "bluesky" and refresh_tok and (exp - now < 300):
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(
                    "https://bsky.social/xrpc/com.atproto.server.refreshSession",
                    headers={"Authorization": f"Bearer {refresh_tok}"},
                )
            if resp.status_code == 200:
                data = resp.json()
                new_tok = data["accessJwt"]
                new_ref = data.get("refreshJwt") or refresh_tok
                upsert_oauth_token(
                    "bluesky",
                    access_token=new_tok,
                    refresh_token=new_ref,
                    expires_at=now + 7200,
                    account=str(row.get("account") or ""),
                    token_kind="auto_refresh_session",
                    user_id=user_id,
                )
                return new_tok
        except Exception:
            pass

    # Refresh Threads 60-day token when < 7 days remaining
    if platform == "threads" and token_kind == "long_lived_60d" and (exp - now < 7 * 86400):
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(
                    "https://graph.threads.net/refresh_access_token",
                    params={
                        "grant_type": "th_refresh_token",
                        "access_token": str(row["access_token"]),
                    },
                )
            if resp.status_code == 200:
                data = resp.json()
                new_tok = data.get("access_token") or str(row["access_token"])
                new_exp = now + int(data.get("expires_in", LONG_LIVED_60D_SECONDS))
                upsert_oauth_token(
                    "threads",
                    access_token=new_tok,
                    expires_at=new_exp,
                    account=str(row.get("account") or ""),
                    token_kind="long_lived_60d",
                    user_id=user_id,
                )
                return new_tok
        except Exception:
            pass

    return str(row["access_token"]) if exp > now else None


def save_direct_token(
    provider: str,
    access_token: str,
    *,
    account: str = "connected",
    instance: str = "",
    expires_in: int = 0,
    user_id: str = DEFAULT_USER_ID,
) -> Dict[str, object]:
    tok = access_token.strip()
    if not tok:
        raise ValueError("Access token cannot be empty")
    expires_at = (time.time() + expires_in) if expires_in > 0 else 0.0
    targets = ("meta", "facebook", "threads", "instagram") if provider == "meta" else (provider,)
    for plat in targets:
        upsert_oauth_token(
            plat,
            access_token=tok,
            expires_at=expires_at,
            account=account.strip() or "connected",
            instance=instance.strip(),
            token_kind="long_lived" if expires_at == 0 else "timed_token",
            user_id=user_id,
        )
    return {"connected": True, "provider": provider, "account": account.strip() or "connected", "long_lived": True}


async def connect_bluesky_session(
    identifier: str,
    app_password: str,
    *,
    user_id: str = DEFAULT_USER_ID,
) -> Dict[str, object]:
    """Fast native ATProto session login returning accessJwt + long-lived refreshJwt."""
    ident = identifier.strip().lstrip("@")
    pwd = app_password.strip()
    if not ident or not pwd:
        raise ValueError("Bluesky handle and app password are required")
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.post(
            "https://bsky.social/xrpc/com.atproto.server.createSession",
            json={"identifier": ident, "password": pwd},
        )
    if resp.status_code != 200:
        raise ValueError(f"Bluesky login failed (HTTP {resp.status_code})")
    data = resp.json()
    handle = data.get("handle") or ident
    upsert_oauth_token(
        "bluesky",
        access_token=data["accessJwt"],
        refresh_token=data.get("refreshJwt") or "",
        expires_at=time.time() + 7200,
        account=f"@{handle}",
        token_kind="auto_refresh_session",
        user_id=user_id,
    )
    return {
        "connected": True,
        "provider": "bluesky",
        "account": f"@{handle}",
        "token_kind": "auto_refresh_session",
        "long_lived": True,
    }


async def create_mastodon_authorization(
    instance: str = "mastodon.social",
    base_url: Optional[str] = None,
    *,
    user_id: str = DEFAULT_USER_ID,
) -> tuple[str, str]:
    """
    Zero-config Mastodon OAuth: dynamically registers Samvad on any Mastodon instance
    via /api/v1/apps so users log in directly and receive a non-expiring token.
    """
    _cleanup()
    host = instance.strip().lower().replace("https://", "").replace("http://", "").split("/")[0] or "mastodon.social"
    base = (base_url or os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000")).rstrip("/")
    redirect_uri = f"{base}/api/oauth/mastodon/callback"
    async with httpx.AsyncClient(timeout=8.0) as client:
        app_resp = await client.post(
            f"https://{host}/api/v1/apps",
            data={
                "client_name": "Samvad Social Reader",
                "redirect_uris": redirect_uri,
                "scopes": "read",
                "website": base,
            },
        )
    if app_resp.status_code != 200:
        raise ValueError(f"Could not register OAuth app on {host} (HTTP {app_resp.status_code})")
    app_data = app_resp.json()
    state = secrets.token_urlsafe(32)
    _store_pending(
        state,
        {
            "provider": "mastodon",
            "user_id": user_id,
            "instance": host,
            "client_id": app_data["client_id"],
            "client_secret": app_data["client_secret"],
            "redirect_uri": redirect_uri,
            "expires": str(time.time() + 600),
        },
    )
    params = urlencode({
        "client_id": app_data["client_id"],
        "scope": "read",
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
    })
    return f"https://{host}/oauth/authorize?{params}", state


def disconnect(platform: str, *, user_id: str = DEFAULT_USER_ID) -> None:
    delete_oauth_token(platform, user_id=user_id)


def create_authorization(
    provider: str,
    base_url: Optional[str] = None,
    redirect_uri_override: Optional[str] = None,
    *,
    user_id: str = DEFAULT_USER_ID,
) -> tuple[str, str]:
    _cleanup()
    state = secrets.token_urlsafe(32)
    base = (base_url or os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000")).rstrip("/")

    if provider == "x":
        stored_cfg = get_oauth_app_config("x") or {}
        client_id = os.getenv("X_CLIENT_ID") or stored_cfg.get("client_id", "")
        if not client_id:
            raise ValueError("X_CLIENT_ID is not configured")
        verifier, challenge = _pkce()
        redirect_uri = (redirect_uri_override or stored_cfg.get("redirect_uri") or f"{base}/api/oauth/x/callback").strip()
        _store_pending(
            state,
            {
                "provider": "x",
                "user_id": user_id,
                "verifier": verifier,
                "redirect_uri": redirect_uri,
                "expires": str(time.time() + 600),
            },
        )
        params = urlencode(
            {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": "tweet.read users.read offline.access",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            quote_via=lambda s, safe="", encoding=None, errors=None: quote(s, safe="", encoding=encoding, errors=errors),
        )
        return f"https://x.com/i/oauth2/authorize?{params}", state

    if provider == "threads":
        stored_cfg = get_oauth_app_config("threads") or {}
        app_id = (os.getenv("THREADS_APP_ID") or stored_cfg.get("client_id", "")).strip()
        if not app_id:
            raise ValueError(
                "THREADS_APP_ID is not configured. Threads requires its own Threads App ID "
                "(separate from META_APP_ID) from Meta Developers → Use cases → Access the Threads API → Settings."
            )
        redirect_uri = (redirect_uri_override or stored_cfg.get("redirect_uri") or f"{base}/api/oauth/threads/callback").strip()
        _store_pending(
            state,
            {
                "provider": "threads",
                "user_id": user_id,
                "redirect_uri": redirect_uri,
                "expires": str(time.time() + 600),
            },
        )
        params = urlencode({
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "scope": "threads_basic,threads_content_publish",
            "response_type": "code",
            "state": state,
        })
        return f"https://threads.net/oauth/authorize?{params}", state

    if provider in {"meta", "facebook", "instagram"}:
        stored_cfg = get_oauth_app_config("meta") or {}
        app_id = (os.getenv("META_APP_ID") or stored_cfg.get("client_id", "")).strip()
        if not app_id:
            raise ValueError("META_APP_ID is not configured")
        redirect_uri = (redirect_uri_override or stored_cfg.get("redirect_uri") or f"{base}/api/oauth/meta/callback").strip()
        _store_pending(
            state,
            {
                "provider": "meta",
                "user_id": user_id,
                "redirect_uri": redirect_uri,
                "expires": str(time.time() + 600),
            },
        )
        meta_scopes = os.getenv("META_SCOPES", "public_profile").strip() or "public_profile"
        config_id = os.getenv("META_LOGIN_CONFIG_ID", "").strip()
        oauth_params = {
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": state,
        }
        if config_id:
            oauth_params["config_id"] = config_id
        else:
            oauth_params["scope"] = meta_scopes
        params = urlencode(oauth_params)
        return f"https://www.facebook.com/v21.0/dialog/oauth?{params}", state

    raise ValueError("Unsupported OAuth provider")


async def exchange_authorization(provider: str, code: str, state: str) -> str:
    _cleanup()
    pending = _pop_pending(state)
    if not pending or pending.get("provider") != provider:
        raise ValueError("Invalid or expired OAuth state (try starting sign-in again)")

    uid = str(pending.get("user_id") or DEFAULT_USER_ID)
    base = os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:8000").rstrip("/")

    if provider == "x":
        stored_cfg = get_oauth_app_config("x") or {}
        client_id = os.getenv("X_CLIENT_ID") or stored_cfg.get("client_id", "")
        client_secret = os.getenv("X_CLIENT_SECRET") or stored_cfg.get("client_secret", "")
        redirect_uri = pending.get("redirect_uri") or f"{base}/api/oauth/x/callback"
        async with httpx.AsyncClient(timeout=10.0) as client:
            auth = (client_id, client_secret) if client_secret else None
            resp = await client.post(
                "https://api.x.com/2/oauth2/token",
                auth=auth,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": client_id,
                    "code_verifier": pending["verifier"],
                },
            )
        if resp.status_code != 200:
            raise ValueError(_extract_oauth_error(resp, "X OAuth token exchange failed"))
        data = resp.json()
        access_token = data["access_token"]
        refresh_token = data.get("refresh_token") or ""
        expires_in = int(data.get("expires_in", 7200))

        async with httpx.AsyncClient(timeout=10.0) as client:
            me_resp = await client.get(
                "https://api.x.com/2/users/me",
                params={"user.fields": "name,username"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        account = me_resp.json().get("data", {}).get("username", "connected") if me_resp.status_code == 200 else "connected"
        upsert_oauth_token(
            "x",
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=time.time() + expires_in,
            account=account,
            token_kind="auto_refresh_offline" if refresh_token else "timed_token",
            user_id=uid,
        )
        return account

    if provider == "threads":
        stored_cfg = get_oauth_app_config("threads") or {}
        app_id = (os.getenv("THREADS_APP_ID") or stored_cfg.get("client_id", "")).strip()
        app_secret = (os.getenv("THREADS_APP_SECRET") or stored_cfg.get("client_secret", "")).strip()
        redirect_uri = pending.get("redirect_uri") or stored_cfg.get("redirect_uri") or f"{base}/api/oauth/threads/callback"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                "https://graph.threads.net/oauth/access_token",
                data={
                    "client_id": app_id,
                    "client_secret": app_secret,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                    "code": code,
                },
            )
            if resp.status_code != 200:
                raise ValueError(_extract_oauth_error(resp, "Threads OAuth token exchange failed"))
            data = resp.json()
            access_token = data["access_token"]
            expires_in = int(data.get("expires_in", 3600))
            token_kind = "short_lived"

            # Exchange 1-hour Threads token for a 60-day long-lived Threads token
            if app_secret:
                ll_resp = await client.get(
                    "https://graph.threads.net/access_token",
                    params={
                        "grant_type": "th_exchange_token",
                        "client_secret": app_secret,
                        "access_token": access_token,
                    },
                )
                if ll_resp.status_code == 200:
                    ll_data = ll_resp.json()
                    access_token = ll_data.get("access_token") or access_token
                    expires_in = int(ll_data.get("expires_in", LONG_LIVED_60D_SECONDS))
                    token_kind = "long_lived_60d"

            me_resp = await client.get(
                "https://graph.threads.net/v1.0/me",
                params={"fields": "id,username", "access_token": access_token},
            )
        account = me_resp.json().get("username", "connected") if me_resp.status_code == 200 else "connected"
        upsert_oauth_token(
            "threads",
            access_token=access_token,
            expires_at=time.time() + expires_in,
            account=account,
            token_kind=token_kind,
            user_id=uid,
        )
        return account

    if provider == "mastodon":
        host = pending["instance"]
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"https://{host}/oauth/token",
                data={
                    "client_id": pending["client_id"],
                    "client_secret": pending["client_secret"],
                    "redirect_uri": pending["redirect_uri"],
                    "grant_type": "authorization_code",
                    "code": code,
                    "scope": "read",
                },
            )
            if resp.status_code != 200:
                raise ValueError(_extract_oauth_error(resp, "Mastodon OAuth token exchange failed"))
            access_token = resp.json()["access_token"]
            me_resp = await client.get(
                f"https://{host}/api/v1/accounts/verify_credentials",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        acct = me_resp.json().get("acct", "connected") if me_resp.status_code == 200 else "connected"
        handle = f"@{acct}@{host}"
        upsert_oauth_token(
            "mastodon",
            access_token=access_token,
            expires_at=0.0,
            account=handle,
            instance=host,
            token_kind="non_expiring",
            user_id=uid,
        )
        return handle

    # Meta (Facebook, Instagram & Threads): exchange short-lived OAuth token -> 60-day long-lived token
    stored_cfg = get_oauth_app_config("meta") or {}
    app_id = (os.getenv("META_APP_ID") or stored_cfg.get("client_id", "")).strip()
    app_secret = (os.getenv("META_APP_SECRET") or stored_cfg.get("client_secret", "")).strip()
    redirect_uri = pending.get("redirect_uri") or stored_cfg.get("redirect_uri") or f"{base}/api/oauth/meta/callback"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(
            "https://graph.facebook.com/v21.0/oauth/access_token",
            params={
                "client_id": app_id,
                "client_secret": app_secret,
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
        if resp.status_code != 200:
            raise ValueError(_extract_oauth_error(resp, "Meta OAuth token exchange failed"))
        data = resp.json()
        access_token = data["access_token"]
        expires_in = int(data.get("expires_in", 3600))
        token_kind = "short_lived"

        if app_id and app_secret:
            ll_resp = await client.get(
                "https://graph.facebook.com/v21.0/oauth/access_token",
                params={
                    "grant_type": "fb_exchange_token",
                    "client_id": app_id,
                    "client_secret": app_secret,
                    "fb_exchange_token": access_token,
                },
            )
            if ll_resp.status_code == 200:
                ll_data = ll_resp.json()
                access_token = ll_data.get("access_token") or access_token
                expires_in = int(ll_data.get("expires_in", LONG_LIVED_60D_SECONDS))
                token_kind = "long_lived_60d"

        me_resp = await client.get(
            "https://graph.facebook.com/v21.0/me",
            params={"fields": "id,name", "access_token": access_token},
        )
    account = me_resp.json().get("name", "connected") if me_resp.status_code == 200 else "connected"
    exp_ts = time.time() + expires_in

    for platform in ("meta", "facebook", "instagram"):
        upsert_oauth_token(
            platform,
            access_token=access_token,
            expires_at=exp_ts,
            account=account,
            token_kind=token_kind,
            user_id=uid,
        )
    if not get_oauth_token_row("threads", user_id=uid):
        upsert_oauth_token(
            "threads",
            access_token=access_token,
            expires_at=exp_ts,
            account=account,
            token_kind=token_kind,
            user_id=uid,
        )
    return account
