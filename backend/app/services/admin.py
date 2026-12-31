from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.services.store import (
    delete_app_setting,
    delete_oauth_app_config,
    get_app_setting,
    get_db_path,
    get_oauth_app_config,
    list_app_settings,
    set_app_setting,
)

ADMIN_COOKIE_NAME = "samvad_admin_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600
_PASSWORD_HASH_KEY = "_admin_password_hash"
_SESSION_SECRET_KEY = "_admin_session_secret"
_PBKDF2_ITERATIONS = 260_000

CONFIG_FIELDS: List[Dict[str, Any]] = [
    # AI & Translation
    {
        "key": "XAI_API_KEY",
        "label": "xAI Grok API Key",
        "group": "ai",
        "secret": True,
        "placeholder": "xai-...",
        "description": "Used for AI fact verification and translation via xAI Grok.",
    },
    {
        "key": "GROK_MODEL",
        "label": "Grok Model",
        "group": "ai",
        "secret": False,
        "default": "grok-2",
        "placeholder": "grok-2",
        "description": "Model ID sent to api.x.ai (for example grok-2 or grok-3-mini).",
    },
    {
        "key": "GEMINI_API_KEY",
        "label": "Google Gemini API Key",
        "group": "ai",
        "secret": True,
        "placeholder": "AIza...",
        "description": "Primary AI engine when configured (gemini-2.5-flash).",
    },
    {
        "key": "OPENAI_API_KEY",
        "label": "OpenAI API Key",
        "group": "ai",
        "secret": True,
        "placeholder": "sk-...",
        "description": "Fallback AI engine (gpt-4o-mini) for fact checks and translation.",
    },
    {
        "key": "GOOGLE_TRANSLATE_API_KEY",
        "label": "Google Cloud Translate Key",
        "group": "ai",
        "secret": True,
        "placeholder": "AIza...",
        "description": "Dedicated paid Cloud Translation v2 fallback if LLM keys are unset.",
    },
    # OAuth Apps
    {
        "key": "THREADS_APP_ID",
        "label": "Threads App ID",
        "group": "oauth",
        "provider": "threads",
        "secret": False,
        "placeholder": "Threads App ID from Meta Developers",
        "description": "Found under Meta Developers -> Use cases -> Access the Threads API -> Settings (separate from Meta App ID).",
    },
    {
        "key": "THREADS_APP_SECRET",
        "label": "Threads App Secret",
        "group": "oauth",
        "provider": "threads",
        "secret": True,
        "placeholder": "Threads App Secret",
        "description": "Secret paired with Threads App ID.",
    },
    {
        "key": "META_APP_ID",
        "label": "Meta App ID (Facebook & Instagram)",
        "group": "oauth",
        "provider": "meta",
        "secret": False,
        "placeholder": "Meta App ID",
        "description": "Used for Facebook and Instagram OAuth sign-in.",
    },
    {
        "key": "META_APP_SECRET",
        "label": "Meta App Secret",
        "group": "oauth",
        "provider": "meta",
        "secret": True,
        "placeholder": "Meta App Secret",
        "description": "Secret paired with Meta App ID.",
    },
    {
        "key": "META_SCOPES",
        "label": "Meta OAuth Scopes",
        "group": "oauth",
        "provider": "meta",
        "secret": False,
        "default": "public_profile",
        "placeholder": "public_profile",
        "description": "Comma-separated scopes requested during Meta login.",
    },
    {
        "key": "META_LOGIN_CONFIG_ID",
        "label": "Meta Login Config ID",
        "group": "oauth",
        "provider": "meta",
        "secret": False,
        "placeholder": "Optional Facebook Login for Business config_id",
        "description": "Optional config_id for Facebook Login for Business.",
    },
    {
        "key": "META_ACCESS_TOKEN",
        "label": "Meta Graph Access Token",
        "group": "oauth",
        "provider": "meta",
        "secret": True,
        "placeholder": "Optional server-side Meta Graph token",
        "description": "Optional app-level Meta Graph API token.",
    },
    {
        "key": "X_CLIENT_ID",
        "label": "X OAuth2 Client ID",
        "group": "oauth",
        "provider": "x",
        "secret": False,
        "placeholder": "X Developer Portal OAuth 2.0 Client ID",
        "description": "Enables one-click X OAuth2 PKCE sign-in for users.",
    },
    {
        "key": "X_CLIENT_SECRET",
        "label": "X OAuth2 Client Secret",
        "group": "oauth",
        "provider": "x",
        "secret": True,
        "placeholder": "X OAuth 2.0 Client Secret",
        "description": "Required for confidential X OAuth2 clients.",
    },
    {
        "key": "X_BEARER_TOKEN",
        "label": "X API Bearer Token",
        "group": "oauth",
        "provider": "x",
        "secret": True,
        "placeholder": "Optional app-only X v2 Bearer Token",
        "description": "Optional server-level X API v2 bearer token for public search.",
    },
    # General
    {
        "key": "PUBLIC_BASE_URL",
        "label": "Public Base URL",
        "group": "general",
        "secret": False,
        "default": "https://localhost:8000",
        "placeholder": "https://sam-vaad.online",
        "description": "Canonical URL used to build OAuth redirect callback URIs (no trailing slash).",
    },
    {
        "key": "ALLOW_PUBLIC_SIGNUP",
        "label": "Allow Public Sign-Up",
        "group": "general",
        "secret": False,
        "default": "true",
        "placeholder": "true or false",
        "description": "Set to false to pause new public user registrations while keeping existing accounts active.",
    },
    {
        "key": "CORS_ORIGINS",
        "label": "Additional CORS Origins",
        "group": "general",
        "secret": False,
        "placeholder": "https://sam-vaad.online",
        "description": "Optional comma-separated extra allowed web origins (restart required if changed).",
    },
]

CONFIG_FIELD_MAP: Dict[str, Dict[str, Any]] = {f["key"]: f for f in CONFIG_FIELDS}
ALLOWED_CONFIG_KEYS = set(CONFIG_FIELD_MAP.keys())


def is_local_host(host: str) -> bool:
    clean = (host or "").strip().lower()
    if not clean:
        return False
    # Handle IPv6 [::1]:8000
    if clean.startswith("[::1]"):
        return True
    hostname = clean.split(":")[0]
    return hostname in {"localhost", "127.0.0.1", "::1"}


def _env_admin_password() -> str:
    return (os.getenv("ADMIN_PASSWORD") or os.getenv("ADMIN_TOKEN") or "").strip()


def _env_admin_password_hash() -> str:
    return (os.getenv("ADMIN_PASSWORD_HASH") or "").strip()


def _hash_password(password: str, salt_hex: Optional[str] = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def _verify_password_hash(password: str, stored: str) -> bool:
    try:
        scheme, iter_s, salt_hex, hash_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_s)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations)
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def is_admin_configured() -> bool:
    if _env_admin_password() or _env_admin_password_hash():
        return True
    return bool(get_app_setting(_PASSWORD_HASH_KEY))


def admin_password_source() -> str:
    if _env_admin_password() or _env_admin_password_hash():
        return "env"
    if get_app_setting(_PASSWORD_HASH_KEY):
        return "db"
    return "unset"


def bootstrap_admin_password(password: str) -> None:
    if is_admin_configured():
        raise ValueError("Admin password is already configured.")
    pw = password.strip()
    if len(pw) < 8:
        raise ValueError("Admin password must be at least 8 characters.")
    set_app_setting(_PASSWORD_HASH_KEY, _hash_password(pw))


def update_admin_password(current_password: str, new_password: str) -> None:
    if _env_admin_password() or _env_admin_password_hash():
        raise ValueError("Admin password is controlled by the ADMIN_PASSWORD environment variable.")
    if not verify_admin_password(current_password):
        raise ValueError("Current password is incorrect.")
    pw = new_password.strip()
    if len(pw) < 8:
        raise ValueError("New password must be at least 8 characters.")
    set_app_setting(_PASSWORD_HASH_KEY, _hash_password(pw))


def verify_admin_password(password: str) -> bool:
    candidate = (password or "").strip()
    if not candidate:
        return False
    env_pw = _env_admin_password()
    if env_pw:
        return hmac.compare_digest(candidate, env_pw)
    env_hash = _env_admin_password_hash()
    if env_hash:
        return _verify_password_hash(candidate, env_hash)
    stored = get_app_setting(_PASSWORD_HASH_KEY)
    if stored:
        return _verify_password_hash(candidate, stored)
    return False


def _get_session_secret() -> bytes:
    env_secret = os.getenv("ADMIN_SESSION_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    stored = get_app_setting(_SESSION_SECRET_KEY)
    if not stored:
        stored = secrets.token_hex(32)
        set_app_setting(_SESSION_SECRET_KEY, stored)
    return stored.encode("utf-8")


def create_session_token(ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    exp = int(time.time()) + max(60, ttl_seconds)
    nonce = secrets.token_hex(12)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(_get_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_session_token(token: Optional[str]) -> bool:
    if not token:
        return False
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            return False
        exp_s, nonce, sig = parts
        exp = int(exp_s)
        if exp <= int(time.time()):
            return False
        payload = f"{exp_s}.{nonce}"
        expected = hmac.new(_get_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)
    except Exception:
        return False


def hydrate_env_from_store() -> int:
    """
    Load persisted app-level settings from SQLite into os.environ on startup.
    Persisted non-empty values take precedence so Admin UI updates survive restarts.
    """
    rows = list_app_settings()
    loaded = 0
    for key, val in rows.items():
        if key not in ALLOWED_CONFIG_KEYS:
            continue
        cleaned = val.strip()
        if cleaned:
            os.environ[key] = cleaned
            loaded += 1
    return loaded


def mask_secret(value: str) -> str:
    val = (value or "").strip()
    if not val:
        return ""
    if len(val) < 8:
        return "••••"
    return f"••••••••{val[-4:]}"


def get_admin_config_snapshot(request_base_url: Optional[str] = None) -> Dict[str, Any]:
    stored = list_app_settings()
    legacy_oauth = {
        "X_CLIENT_ID": (get_oauth_app_config("x") or {}).get("client_id", ""),
        "X_CLIENT_SECRET": (get_oauth_app_config("x") or {}).get("client_secret", ""),
        "THREADS_APP_ID": (get_oauth_app_config("threads") or {}).get("client_id", ""),
        "THREADS_APP_SECRET": (get_oauth_app_config("threads") or {}).get("client_secret", ""),
        "META_APP_ID": (get_oauth_app_config("meta") or {}).get("client_id", ""),
        "META_APP_SECRET": (get_oauth_app_config("meta") or {}).get("client_secret", ""),
    }
    items: List[Dict[str, Any]] = []
    for meta in CONFIG_FIELDS:
        key = meta["key"]
        is_secret = bool(meta["secret"])
        db_val = (stored.get(key) or "").strip()
        env_val = (os.getenv(key) or "").strip()
        legacy_val = (legacy_oauth.get(key) or "").strip()
        effective = env_val or db_val or legacy_val

        if db_val:
            source = "admin"
        elif env_val:
            source = "env"
        elif legacy_val:
            source = "admin"
        else:
            source = "unset"

        entry: Dict[str, Any] = {
            "key": key,
            "label": meta["label"],
            "group": meta["group"],
            "secret": is_secret,
            "placeholder": meta.get("placeholder", ""),
            "description": meta.get("description", ""),
            "default": meta.get("default", ""),
            "is_set": bool(effective),
            "source": source,
        }
        if meta.get("provider"):
            entry["provider"] = meta["provider"]
        if is_secret:
            entry["masked"] = mask_secret(effective)
        else:
            entry["value"] = effective
        items.append(entry)

    public_base = (
        os.getenv("PUBLIC_BASE_URL")
        or request_base_url
        or "https://localhost:8000"
    ).strip().rstrip("/")

    callbacks = {
        "threads": f"{public_base}/api/oauth/threads/callback",
        "meta": f"{public_base}/api/oauth/meta/callback",
        "x": f"{public_base}/api/oauth/x/callback",
        "mastodon": f"{public_base}/api/oauth/mastodon/callback",
    }

    db_path = get_db_path()
    return {
        "fields": items,
        "callbacks": callbacks,
        "public_base_url": public_base,
        "password_source": admin_password_source(),
        "system": {
            "db_path": str(db_path),
            "db_exists": db_path.exists(),
            "persistent_volume": str(db_path).startswith("/data"),
        },
    }


def apply_admin_config_updates(
    updates: Dict[str, Optional[str]],
    clear_keys: Optional[List[str]] = None,
) -> Tuple[List[str], List[str]]:
    """
    Persist allowlisted app-level settings to SQLite and apply them immediately to os.environ.
    - Empty string values for secret keys are ignored (so leaving a password input blank keeps the existing secret).
    - To remove a key, include it in `clear_keys` (or pass empty string for non-secret keys).
    Returns (updated_keys, cleared_keys).
    """
    updated: List[str] = []
    cleared: List[str] = []
    clear_set = {k for k in (clear_keys or []) if k in ALLOWED_CONFIG_KEYS}

    for key in clear_set:
        delete_app_setting(key)
        os.environ.pop(key, None)
        if key in {"X_CLIENT_ID", "X_CLIENT_SECRET"}:
            delete_oauth_app_config("x")
        elif key in {"THREADS_APP_ID", "THREADS_APP_SECRET"}:
            delete_oauth_app_config("threads")
        elif key in {"META_APP_ID", "META_APP_SECRET"}:
            delete_oauth_app_config("meta")
        cleared.append(key)

    for key, raw_val in (updates or {}).items():
        if key not in ALLOWED_CONFIG_KEYS or key in clear_set:
            continue
        meta = CONFIG_FIELD_MAP[key]
        val = (raw_val or "").strip()

        if key == "PUBLIC_BASE_URL" and val:
            val = val.rstrip("/")

        if not val:
            if meta["secret"]:
                # Blank secret input means "keep existing value unchanged"
                continue
            # Clearing a non-secret input deletes override
            delete_app_setting(key)
            os.environ.pop(key, None)
            cleared.append(key)
            continue

        set_app_setting(key, val)
        os.environ[key] = val
        updated.append(key)

    return updated, cleared


def _sanitize_error(detail: str, secrets_to_scrub: List[str]) -> str:
    clean = (detail or "").strip()
    for secret in secrets_to_scrub:
        if secret and len(secret) >= 6:
            clean = clean.replace(secret, "••••")
    return clean[:240]


async def test_ai_engine(provider: str) -> Dict[str, Any]:
    prov = (provider or "").strip().lower()
    t0 = time.perf_counter()

    if prov == "grok":
        key = (os.getenv("XAI_API_KEY") or "").strip()
        model = (os.getenv("GROK_MODEL") or "grok-2").strip() or "grok-2"
        if not key:
            return {"ok": False, "provider": prov, "model": model, "detail": "XAI_API_KEY is not configured.", "latency_ms": 0}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://api.x.ai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "temperature": 0,
                        "max_tokens": 5,
                        "messages": [{"role": "user", "content": "Reply with OK"}],
                    },
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                reply = (resp.json().get("choices", [{}])[0].get("message", {}).get("content") or "OK").strip()
                return {"ok": True, "provider": prov, "model": model, "detail": f"Connected ({reply[:30]})", "latency_ms": ms}
            err_msg = ""
            try:
                body = resp.json()
                err_msg = str(body.get("error") or body.get("message") or resp.text)
            except Exception:
                err_msg = resp.text
            return {
                "ok": False,
                "provider": prov,
                "model": model,
                "detail": _sanitize_error(f"HTTP {resp.status_code}: {err_msg}", [key]),
                "latency_ms": ms,
            }
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return {"ok": False, "provider": prov, "model": model, "detail": _sanitize_error(str(exc), [key]), "latency_ms": ms}

    if prov == "gemini":
        key = (os.getenv("GEMINI_API_KEY") or "").strip()
        model = "gemini-2.5-flash"
        if not key:
            return {"ok": False, "provider": prov, "model": model, "detail": "GEMINI_API_KEY is not configured.", "latency_ms": 0}
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    url,
                    params={"key": key},
                    json={"contents": [{"parts": [{"text": "Reply with OK"}]}], "generationConfig": {"maxOutputTokens": 5}},
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                return {"ok": True, "provider": prov, "model": model, "detail": "Connected (Gemini API ready)", "latency_ms": ms}
            err_msg = ""
            try:
                err_msg = str(resp.json().get("error", {}).get("message") or resp.text)
            except Exception:
                err_msg = resp.text
            return {
                "ok": False,
                "provider": prov,
                "model": model,
                "detail": _sanitize_error(f"HTTP {resp.status_code}: {err_msg}", [key]),
                "latency_ms": ms,
            }
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return {"ok": False, "provider": prov, "model": model, "detail": _sanitize_error(str(exc), [key]), "latency_ms": ms}

    if prov == "openai":
        key = (os.getenv("OPENAI_API_KEY") or "").strip()
        model = "gpt-4o-mini"
        if not key:
            return {"ok": False, "provider": prov, "model": model, "detail": "OPENAI_API_KEY is not configured.", "latency_ms": 0}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": model,
                        "temperature": 0,
                        "max_tokens": 5,
                        "messages": [{"role": "user", "content": "Reply with OK"}],
                    },
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                return {"ok": True, "provider": prov, "model": model, "detail": "Connected (OpenAI API ready)", "latency_ms": ms}
            err_msg = ""
            try:
                err_msg = str(resp.json().get("error", {}).get("message") or resp.text)
            except Exception:
                err_msg = resp.text
            return {
                "ok": False,
                "provider": prov,
                "model": model,
                "detail": _sanitize_error(f"HTTP {resp.status_code}: {err_msg}", [key]),
                "latency_ms": ms,
            }
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return {"ok": False, "provider": prov, "model": model, "detail": _sanitize_error(str(exc), [key]), "latency_ms": ms}

    if prov == "google_translate":
        key = (os.getenv("GOOGLE_TRANSLATE_API_KEY") or "").strip()
        model = "google-translate-v2"
        if not key:
            return {"ok": False, "provider": prov, "model": model, "detail": "GOOGLE_TRANSLATE_API_KEY is not configured.", "latency_ms": 0}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://translation.googleapis.com/language/translate/v2",
                    params={"key": key},
                    json={"q": "hello", "target": "es", "format": "text"},
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                tr = resp.json().get("data", {}).get("translations", [{}])[0].get("translatedText", "")
                return {"ok": True, "provider": prov, "model": model, "detail": f"Connected (hello -> {tr})", "latency_ms": ms}
            err_msg = ""
            try:
                err_msg = str(resp.json().get("error", {}).get("message") or resp.text)
            except Exception:
                err_msg = resp.text
            return {
                "ok": False,
                "provider": prov,
                "model": model,
                "detail": _sanitize_error(f"HTTP {resp.status_code}: {err_msg}", [key]),
                "latency_ms": ms,
            }
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return {"ok": False, "provider": prov, "model": model, "detail": _sanitize_error(str(exc), [key]), "latency_ms": ms}

    return {"ok": False, "provider": prov, "model": "", "detail": f"Unsupported provider: {prov}", "latency_ms": 0}
