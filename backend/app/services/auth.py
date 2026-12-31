from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional

from app.services.store import (
    create_api_token,
    create_user,
    delete_api_token,
    get_app_setting,
    get_user_by_api_token_hash,
    get_user_by_id,
    get_user_by_identifier,
    list_api_tokens,
    set_app_setting,
    touch_user_login,
)

USER_COOKIE_NAME = "samvad_session"
USER_SESSION_TTL_SECONDS = 14 * 24 * 3600
_USER_SESSION_SECRET_KEY = "_user_session_secret"
_PBKDF2_ITERATIONS = 260_000

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def is_public_signup_enabled() -> bool:
    raw = (os.getenv("ALLOW_PUBLIC_SIGNUP") or get_app_setting("ALLOW_PUBLIC_SIGNUP") or "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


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


def _get_user_session_secret() -> bytes:
    env_secret = (os.getenv("USER_SESSION_SECRET") or os.getenv("ADMIN_SESSION_SECRET") or "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    stored = get_app_setting(_USER_SESSION_SECRET_KEY)
    if not stored:
        stored = secrets.token_hex(32)
        set_app_setting(_USER_SESSION_SECRET_KEY, stored)
    return stored.encode("utf-8")


def public_user_dict(user: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(user["id"]),
        "username": str(user["username"]),
        "email": str(user.get("email") or ""),
        "display_name": str(user.get("display_name") or user["username"]),
        "role": str(user.get("role") or "member"),
        "created_at": str(user.get("created_at") or ""),
    }


def register_user(
    *,
    username: str,
    password: str,
    email: str = "",
    display_name: str = "",
) -> Dict[str, Any]:
    if not is_public_signup_enabled():
        raise PermissionError("Public account registration is currently disabled on this server.")
    clean_username = (username or "").strip().lstrip("@")
    if not _USERNAME_RE.match(clean_username):
        raise ValueError("Username must be 3–32 characters using letters, numbers, '.', '_', or '-'.")
    clean_email = (email or "").strip().lower()
    if clean_email and not _EMAIL_RE.match(clean_email):
        raise ValueError("Please enter a valid email address.")
    pw = (password or "").strip()
    if len(pw) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if len(pw) > 128:
        raise ValueError("Password is too long (max 128 characters).")
    dname = (display_name or "").strip()[:60] or clean_username
    row = create_user(
        username=clean_username,
        email=clean_email or None,
        display_name=dname,
        password_hash=_hash_password(pw),
        role="member",
    )
    return public_user_dict(row)


def authenticate_user(identifier: str, password: str) -> Optional[Dict[str, Any]]:
    ident = (identifier or "").strip().lstrip("@")
    pw = (password or "").strip()
    if not ident or not pw:
        return None
    row = get_user_by_identifier(ident)
    if not row:
        return None
    if not _verify_password_hash(pw, row["password_hash"]):
        return None
    touch_user_login(row["id"])
    return public_user_dict(row)


def create_user_session_token(user_id: str, ttl_seconds: int = USER_SESSION_TTL_SECONDS) -> str:
    exp = int(time.time()) + max(60, ttl_seconds)
    nonce = secrets.token_hex(12)
    payload = f"{user_id}.{exp}.{nonce}"
    sig = hmac.new(_get_user_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_user_session_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    try:
        parts = token.strip().split(".")
        if len(parts) != 4:
            return None
        uid, exp_s, nonce, sig = parts
        if int(exp_s) <= int(time.time()):
            return None
        payload = f"{uid}.{exp_s}.{nonce}"
        expected = hmac.new(_get_user_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        row = get_user_by_id(uid)
        return public_user_dict(row) if row else None
    except Exception:
        return None


def _hash_api_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def issue_personal_api_token(user_id: str, label: str = "Chrome Extension") -> Dict[str, Any]:
    raw_token = f"sv_{secrets.token_urlsafe(32)}"
    token_hash = _hash_api_token(raw_token)
    prefix = f"{raw_token[:10]}…"
    meta = create_api_token(
        user_id=user_id,
        label=label,
        token_hash=token_hash,
        token_prefix=prefix,
    )
    return {**meta, "token": raw_token}


def resolve_user_from_api_token(raw_token: Optional[str]) -> Optional[Dict[str, Any]]:
    tok = (raw_token or "").strip()
    if not tok.startswith("sv_") or len(tok) < 20:
        return None
    row = get_user_by_api_token_hash(_hash_api_token(tok))
    return public_user_dict(row) if row else None


def list_user_api_tokens(user_id: str) -> List[Dict[str, Any]]:
    return list_api_tokens(user_id)


def revoke_user_api_token(user_id: str, token_id: str) -> bool:
    return delete_api_token(user_id, token_id)
