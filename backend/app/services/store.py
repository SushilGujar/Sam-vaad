from __future__ import annotations

import json
import math
import os
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.schemas import Platform, RawPost

BASE_SLEEP_SECONDS = 1800  # 30 minutes base sleep after 1st viewed session

DEFAULT_DB_PATH = Path(__file__).resolve().parents[2] / "samvad.db"


def _db_path() -> Path:
    custom = os.getenv("SAMVAD_DB_PATH")
    return Path(custom) if custom else DEFAULT_DB_PATH


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS user_posts (
                id TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                author TEXT NOT NULL,
                author_handle TEXT NOT NULL,
                text TEXT NOT NULL,
                url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                language TEXT,
                external_urls TEXT NOT NULL DEFAULT '[]',
                media_type TEXT NOT NULL DEFAULT 'text',
                metadata TEXT NOT NULL DEFAULT '{}',
                likes INTEGER NOT NULL DEFAULT 1,
                reposts INTEGER NOT NULL DEFAULT 0,
                replies INTEGER NOT NULL DEFAULT 0,
                views INTEGER NOT NULL DEFAULT 120
            );

            CREATE TABLE IF NOT EXISTS bookmarks (
                post_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS endorsements (
                post_id TEXT PRIMARY KEY,
                count INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS community_notes (
                id TEXT PRIMARY KEY,
                post_id TEXT NOT NULL,
                author TEXT NOT NULL,
                note_text TEXT NOT NULL,
                source_url TEXT NOT NULL DEFAULT '',
                helpful_count INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS followed_authors (
                author_handle TEXT PRIMARY KEY,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS post_views (
                post_id TEXT PRIMARY KEY,
                view_sessions INTEGER NOT NULL DEFAULT 0,
                last_session_id TEXT NOT NULL DEFAULT '',
                last_viewed_at TEXT NOT NULL,
                sleep_seconds INTEGER NOT NULL DEFAULT 0,
                sleep_until TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS oauth_tokens (
                provider TEXT PRIMARY KEY,
                access_token TEXT NOT NULL,
                refresh_token TEXT NOT NULL DEFAULT '',
                expires_at REAL NOT NULL DEFAULT 0,
                account TEXT NOT NULL DEFAULT '',
                instance TEXT NOT NULL DEFAULT '',
                token_kind TEXT NOT NULL DEFAULT 'long_lived',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS oauth_app_configs (
                provider TEXT PRIMARY KEY,
                client_id TEXT NOT NULL,
                client_secret TEXT NOT NULL DEFAULT '',
                redirect_uri TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS oauth_states (
                state TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            """
        )


def create_user_post(
    *,
    author: str,
    author_handle: str,
    text: str,
    external_urls: Optional[List[str]] = None,
    image_url: Optional[str] = None,
    language: Optional[str] = None,
) -> RawPost:
    init_db()
    post_id = f"samvad-{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    urls = external_urls or []
    metadata: Dict[str, Any] = {}
    media_type = "text"
    if image_url and image_url.strip():
        media_type = "image"
        metadata = {"media": [{"type": "image", "url": image_url.strip(), "alt": "Attached media"}]}

    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO user_posts (
                id, platform, author, author_handle, text, url, created_at,
                language, external_urls, media_type, metadata, likes, reposts, replies, views
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                post_id,
                Platform.MANUAL.value,
                author.strip() or "Samvad Member",
                author_handle.strip() or "@member",
                text.strip(),
                "",
                now_iso,
                language,
                json.dumps(urls),
                media_type,
                json.dumps(metadata),
                1,
                0,
                0,
                150,
            ),
        )

    return RawPost(
        id=post_id,
        platform=Platform.MANUAL,
        author=author.strip() or "Samvad Member",
        author_handle=author_handle.strip() or "@member",
        author_verified=True,
        author_followers=1200,
        text=text.strip(),
        created_at=now_iso,
        language=language,
        external_urls=urls,
        media_type=media_type,
        metadata=metadata,
        likes=1,
        views=150,
    )


def ingest_synced_posts(posts: List[RawPost]) -> int:
    """Persist posts synced from the user's logged-in browser tabs via the Samvad extension."""
    init_db()
    inserted = 0
    with _connect() as conn:
        for p in posts:
            txt = (p.text or "").strip()
            if len(txt) < 12:
                continue
            post_id = p.id or f"sync-{p.platform.value}-{uuid.uuid4().hex[:8]}"
            existing = conn.execute("SELECT 1 FROM user_posts WHERE id = ? OR text = ?", (post_id, txt)).fetchone()
            if existing:
                continue
            conn.execute(
                """
                INSERT INTO user_posts (
                    id, platform, author, author_handle, text, url, created_at,
                    language, external_urls, media_type, metadata, likes, reposts, replies, views
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    post_id,
                    p.platform.value,
                    p.author or p.platform.value,
                    p.author_handle or f"@{p.platform.value}",
                    txt,
                    p.url or "",
                    p.created_at or datetime.now(timezone.utc).isoformat(),
                    p.language,
                    json.dumps(p.external_urls or []),
                    p.media_type or "text",
                    json.dumps(p.metadata or {}),
                    int(p.likes or 0),
                    int(p.reposts or 0),
                    int(p.replies or 0),
                    int(p.views or 120),
                ),
            )
            inserted += 1
    return inserted


def list_user_posts() -> List[RawPost]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM user_posts ORDER BY created_at DESC").fetchall()
    posts: List[RawPost] = []
    for r in rows:
        posts.append(
            RawPost(
                id=r["id"],
                platform=Platform(r["platform"]),
                author=r["author"],
                author_handle=r["author_handle"],
                author_verified=True,
                author_followers=1200,
                text=r["text"],
                url=r["url"],
                created_at=r["created_at"],
                language=r["language"],
                external_urls=json.loads(r["external_urls"] or "[]"),
                media_type=r["media_type"],
                metadata=json.loads(r["metadata"] or "{}"),
                likes=r["likes"],
                reposts=r["reposts"],
                replies=r["replies"],
                views=r["views"],
            )
        )
    return posts


def toggle_bookmark(post_id: str) -> bool:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT 1 FROM bookmarks WHERE post_id = ?", (post_id,)).fetchone()
        if row:
            conn.execute("DELETE FROM bookmarks WHERE post_id = ?", (post_id,))
            return False
        conn.execute(
            "INSERT INTO bookmarks (post_id, created_at) VALUES (?, ?)",
            (post_id, datetime.now(timezone.utc).isoformat()),
        )
        return True


def list_bookmarks() -> List[str]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT post_id FROM bookmarks ORDER BY created_at DESC").fetchall()
    return [r["post_id"] for r in rows]


def toggle_follow(author_handle: str) -> bool:
    init_db()
    key = author_handle.strip()
    if not key:
        return False
    with _connect() as conn:
        row = conn.execute("SELECT 1 FROM followed_authors WHERE author_handle = ?", (key,)).fetchone()
        if row:
            conn.execute("DELETE FROM followed_authors WHERE author_handle = ?", (key,))
            return False
        conn.execute(
            "INSERT INTO followed_authors (author_handle, created_at) VALUES (?, ?)",
            (key, datetime.now(timezone.utc).isoformat()),
        )
        return True


def list_followed() -> List[str]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT author_handle FROM followed_authors").fetchall()
    return [r["author_handle"] for r in rows]


def endorse_post(post_id: str) -> int:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT count FROM endorsements WHERE post_id = ?", (post_id,)).fetchone()
        next_count = int(row["count"]) + 1 if row else 1
        conn.execute(
            """
            INSERT INTO endorsements (post_id, count) VALUES (?, ?)
            ON CONFLICT(post_id) DO UPDATE SET count = excluded.count
            """,
            (post_id, next_count),
        )
        return next_count


def list_endorsements() -> Dict[str, int]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT post_id, count FROM endorsements").fetchall()
    return {r["post_id"]: int(r["count"]) for r in rows}


def add_community_note(
    *,
    post_id: str,
    author: str,
    note_text: str,
    source_url: str = "",
) -> Dict[str, Any]:
    init_db()
    note_id = f"note-{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO community_notes (id, post_id, author, note_text, source_url, helpful_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (note_id, post_id, author.strip() or "Community Reviewer", note_text.strip(), source_url.strip(), 1, now_iso),
        )
    return {
        "id": note_id,
        "post_id": post_id,
        "author": author.strip() or "Community Reviewer",
        "note_text": note_text.strip(),
        "source_url": source_url.strip(),
        "helpful_count": 1,
        "created_at": now_iso,
    }


def list_community_notes() -> Dict[str, List[Dict[str, Any]]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM community_notes ORDER BY created_at DESC").fetchall()
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        grouped.setdefault(r["post_id"], []).append(
            {
                "id": r["id"],
                "post_id": r["post_id"],
                "author": r["author"],
                "note_text": r["note_text"],
                "source_url": r["source_url"],
                "helpful_count": int(r["helpful_count"]),
                "created_at": r["created_at"],
            }
        )
    return grouped


def compute_sleep_duration_seconds(
    view_sessions: int,
    base_seconds: int = BASE_SLEEP_SECONDS,
) -> int:
    """
    Incremental sleep duration using natural log of per-session view count:
    sleep_seconds(s) = base_seconds * (1 + ln(s)), for s >= 1.
    """
    s = max(1, int(view_sessions))
    return int(round(base_seconds * (1.0 + math.log(s))))


def record_post_view(
    post_id: str,
    session_id: str,
    *,
    now: Optional[datetime] = None,
    base_seconds: int = BASE_SLEEP_SECONDS,
) -> Dict[str, Any]:
    """
    Record that a post was viewed in `session_id`.
    If this is a new session for the post, increment `view_sessions` and sleep it
    for `base_seconds * (1 + ln(view_sessions))`.
    Repeated views inside the same `session_id` are idempotent.
    """
    init_db()
    current_time = now or datetime.now(timezone.utc)
    sess = session_id.strip() or "default-session"

    with _connect() as conn:
        row = conn.execute("SELECT * FROM post_views WHERE post_id = ?", (post_id,)).fetchone()
        if row and row["last_session_id"] == sess:
            return {
                "post_id": post_id,
                "view_sessions": int(row["view_sessions"]),
                "sleep_seconds": int(row["sleep_seconds"]),
                "sleep_until": row["sleep_until"],
                "incremented": False,
            }

        next_sessions = (int(row["view_sessions"]) + 1) if row else 1
        sleep_seconds = compute_sleep_duration_seconds(next_sessions, base_seconds=base_seconds)
        sleep_until_dt = current_time + timedelta(seconds=sleep_seconds)
        sleep_until_iso = sleep_until_dt.isoformat()
        now_iso = current_time.isoformat()

        conn.execute(
            """
            INSERT INTO post_views (
                post_id, view_sessions, last_session_id, last_viewed_at, sleep_seconds, sleep_until
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(post_id) DO UPDATE SET
                view_sessions = excluded.view_sessions,
                last_session_id = excluded.last_session_id,
                last_viewed_at = excluded.last_viewed_at,
                sleep_seconds = excluded.sleep_seconds,
                sleep_until = excluded.sleep_until
            """,
            (post_id, next_sessions, sess, now_iso, sleep_seconds, sleep_until_iso),
        )

    return {
        "post_id": post_id,
        "view_sessions": next_sessions,
        "sleep_seconds": sleep_seconds,
        "sleep_until": sleep_until_iso,
        "incremented": True,
    }


def wake_post(post_id: str) -> bool:
    """Clear the active sleep timer for a post while retaining its session view history."""
    init_db()
    past_iso = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE post_views SET sleep_until = ? WHERE post_id = ?",
            (past_iso, post_id),
        )
        return cur.rowcount > 0


def list_post_views() -> Dict[str, Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM post_views").fetchall()
    return {
        r["post_id"]: {
            "view_sessions": int(r["view_sessions"]),
            "last_session_id": r["last_session_id"],
            "last_viewed_at": r["last_viewed_at"],
            "sleep_seconds": int(r["sleep_seconds"]),
            "sleep_until": r["sleep_until"],
        }
        for r in rows
    }


def upsert_oauth_token(
    provider: str,
    *,
    access_token: str,
    refresh_token: str = "",
    expires_at: float = 0.0,
    account: str = "",
    instance: str = "",
    token_kind: str = "long_lived",
) -> None:
    init_db()
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO oauth_tokens (
                provider, access_token, refresh_token, expires_at, account, instance, token_kind, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider) DO UPDATE SET
                access_token = excluded.access_token,
                refresh_token = CASE
                    WHEN excluded.refresh_token != '' THEN excluded.refresh_token
                    ELSE oauth_tokens.refresh_token
                END,
                expires_at = excluded.expires_at,
                account = excluded.account,
                instance = excluded.instance,
                token_kind = excluded.token_kind,
                updated_at = excluded.updated_at
            """,
            (provider, access_token, refresh_token or "", float(expires_at or 0.0), account, instance, token_kind, now_iso),
        )


def delete_oauth_token(provider: str) -> None:
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM oauth_tokens WHERE provider = ?", (provider,))


def get_oauth_token_row(provider: str) -> Optional[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM oauth_tokens WHERE provider = ?", (provider,)).fetchone()
    if not row:
        return None
    return {
        "provider": row["provider"],
        "access_token": row["access_token"],
        "refresh_token": row["refresh_token"],
        "expires_at": float(row["expires_at"] or 0.0),
        "account": row["account"],
        "instance": row["instance"],
        "token_kind": row["token_kind"],
        "updated_at": row["updated_at"],
    }


def list_oauth_tokens() -> Dict[str, Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM oauth_tokens").fetchall()
    return {
        r["provider"]: {
            "access_token": r["access_token"],
            "refresh_token": r["refresh_token"],
            "expires_at": float(r["expires_at"] or 0.0),
            "account": r["account"],
            "instance": r["instance"],
            "token_kind": r["token_kind"],
            "updated_at": r["updated_at"],
        }
        for r in rows
    }


def save_oauth_app_config(
    provider: str,
    *,
    client_id: str,
    client_secret: str = "",
    redirect_uri: str = "",
) -> None:
    init_db()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO oauth_app_configs (provider, client_id, client_secret, redirect_uri)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(provider) DO UPDATE SET
                client_id = excluded.client_id,
                client_secret = CASE
                    WHEN excluded.client_secret != '' THEN excluded.client_secret
                    ELSE oauth_app_configs.client_secret
                END,
                redirect_uri = excluded.redirect_uri
            """,
            (provider, client_id.strip(), client_secret.strip(), redirect_uri.strip()),
        )


def get_oauth_app_config(provider: str) -> Optional[Dict[str, str]]:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM oauth_app_configs WHERE provider = ?", (provider,)).fetchone()
    if not row:
        return None
    return {
        "client_id": row["client_id"],
        "client_secret": row["client_secret"],
        "redirect_uri": row["redirect_uri"],
    }


def delete_oauth_app_config(provider: str) -> None:
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM oauth_app_configs WHERE provider = ?", (provider,))


def get_app_setting(key: str) -> Optional[str]:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    if not row:
        return None
    return str(row["value"])


def set_app_setting(key: str, value: str) -> None:
    init_db()
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, now_iso),
        )


def delete_app_setting(key: str) -> None:
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))


def list_app_settings() -> Dict[str, str]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
    return {str(r["key"]): str(r["value"]) for r in rows}


def get_db_path() -> Path:
    return _db_path()


def save_oauth_state(state: str, payload: Dict[str, Any], expires_at: float) -> None:
    init_db()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO oauth_states (state, payload, expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT(state) DO UPDATE SET
                payload = excluded.payload,
                expires_at = excluded.expires_at
            """,
            (state, json.dumps(payload), float(expires_at)),
        )


def pop_oauth_state(state: str, now: float) -> Optional[Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM oauth_states WHERE expires_at <= ?", (float(now),))
        row = conn.execute("SELECT payload, expires_at FROM oauth_states WHERE state = ?", (state,)).fetchone()
        if not row:
            return None
        conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
        if float(row["expires_at"]) <= float(now):
            return None
        try:
            return json.loads(row["payload"])
        except Exception:
            return None
