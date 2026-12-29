from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.schemas import Platform, PostComment, RawPost

BASE_SLEEP_SECONDS = 86400  # 24 hours base sleep after 1st viewed session (scales via ln(sessions))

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
                likes INTEGER NOT NULL DEFAULT 0,
                reposts INTEGER NOT NULL DEFAULT 0,
                replies INTEGER NOT NULL DEFAULT 0,
                views INTEGER NOT NULL DEFAULT 0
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

            CREATE TABLE IF NOT EXISTS post_fingerprints (
                post_id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_post_fingerprints_fp ON post_fingerprints (fingerprint);

            CREATE TABLE IF NOT EXISTS hidden_posts (
                post_id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_hidden_posts_fp ON hidden_posts (fingerprint);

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

            CREATE TABLE IF NOT EXISTS source_rate_limits (
                source_key TEXT PRIMARY KEY,
                strikes INTEGER NOT NULL DEFAULT 0,
                cooldown_until TEXT NOT NULL DEFAULT '',
                last_flood_at TEXT NOT NULL DEFAULT '',
                suppressed_total INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS translation_cache (
                cache_key TEXT PRIMARY KEY,
                translated_text TEXT NOT NULL,
                engine TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS llm_fact_cache (
                cache_key TEXT PRIMARY KEY,
                score INTEGER NOT NULL,
                summary TEXT NOT NULL,
                claims_json TEXT NOT NULL,
                engine TEXT NOT NULL,
                grounded INTEGER NOT NULL DEFAULT 0,
                sources_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );
            """
        )


_SAFE_IMAGE_DATA_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$", re.IGNORECASE)


def _sanitize_compose_image(raw: str) -> Optional[str]:
    clean = (raw or "").strip()
    if not clean:
        return None
    if clean.lower().startswith(("http://", "https://")) and len(clean) <= 2048:
        return clean
    if _SAFE_IMAGE_DATA_RE.match(clean) and len(clean) <= 1_500_000:
        return clean
    return None


def create_user_post(
    *,
    author: str,
    author_handle: str,
    text: str,
    external_urls: Optional[List[str]] = None,
    image_url: Optional[str] = None,
    images: Optional[List[str]] = None,
    quoted_text: Optional[str] = None,
    topic: Optional[str] = None,
    thread_parts: Optional[List[str]] = None,
    notes_policy: Optional[str] = None,
    language: Optional[str] = None,
) -> RawPost:
    init_db()
    post_id = f"samvad-{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_author = author.strip() or "Samvad Member"
    clean_handle = author_handle.strip() or "@member"
    if not clean_handle.startswith("@"):
        clean_handle = f"@{clean_handle}"
    urls = external_urls or []
    metadata: Dict[str, Any] = {}
    media_type = "text"

    media_items: List[Dict[str, Any]] = []
    seen_imgs: set[str] = set()
    raw_imgs = list(images or [])
    if image_url and image_url.strip():
        raw_imgs.insert(0, image_url.strip())
    for raw_img in raw_imgs:
        safe_img = _sanitize_compose_image(raw_img)
        if safe_img and safe_img not in seen_imgs:
            seen_imgs.add(safe_img)
            media_items.append({"type": "image", "url": safe_img, "alt": "Attached media"})
            if len(media_items) >= 4:
                break
    if media_items:
        media_type = "image"
        metadata["media"] = media_items

    clean_quote = (quoted_text or "").strip()[:500] or None
    if clean_quote:
        metadata["_quoted_text"] = clean_quote

    clean_topic = (topic or "").strip().lstrip("#")[:36] or None
    if clean_topic:
        metadata["topic"] = clean_topic

    clean_notes_policy = (notes_policy or "").strip().lower()
    if clean_notes_policy in ("open", "sources_only"):
        metadata["notes_policy"] = clean_notes_policy

    comments: List[PostComment] = []
    cleaned_parts = [p.strip()[:1000] for p in (thread_parts or []) if p and p.strip()][:6]
    if cleaned_parts:
        raw_comments: List[Dict[str, Any]] = []
        for idx, part in enumerate(cleaned_parts, start=1):
            c = PostComment(
                id=f"{post_id}-t{idx}",
                author=clean_author,
                author_handle=clean_handle,
                text=part,
                created_at=now_iso,
                likes=0,
            )
            comments.append(c)
            raw_comments.append(c.model_dump())
        metadata["_comments"] = raw_comments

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
                clean_author,
                clean_handle,
                text.strip(),
                "",
                now_iso,
                language,
                json.dumps(urls),
                media_type,
                json.dumps(metadata),
                0,
                0,
                len(comments),
                0,
            ),
        )

    return RawPost(
        id=post_id,
        platform=Platform.MANUAL,
        author=clean_author,
        author_handle=clean_handle,
        author_verified=False,
        author_followers=0,
        text=text.strip(),
        created_at=now_iso,
        language=language,
        quoted_text=clean_quote,
        external_urls=urls,
        media_type=media_type,
        metadata=metadata,
        comments=comments,
        likes=0,
        replies=len(comments),
        views=0,
    )


_X_STATUS_SUFFIX_RE = re.compile(
    r"^(https?://(?:x\.com|twitter\.com)/[^/?#]+/status/\d+)/(?:analytics|photo/\d+|video/\d+|quotes|retweets|likes).*$",
    re.IGNORECASE,
)


def _normalize_post_url(platform: Platform, url: str) -> str:
    clean = (url or "").strip()
    if platform == Platform.X and clean:
        m = _X_STATUS_SUFFIX_RE.match(clean)
        if m:
            return m.group(1)
    return clean


def _pack_post_metadata(p: RawPost) -> Dict[str, Any]:
    meta = dict(p.metadata or {})
    if p.quoted_text and p.quoted_text.strip():
        meta["_quoted_text"] = p.quoted_text.strip()
    if p.is_repost:
        meta["_is_repost"] = True
    if p.reposted_from:
        meta["_reposted_from"] = p.reposted_from
    if p.comments:
        meta["_comments"] = [
            c.model_dump() if hasattr(c, "model_dump") else dict(c)
            for c in p.comments
        ]
    return meta


def ingest_synced_posts(posts: List[RawPost]) -> int:
    """Persist or enrich posts synced from the user's logged-in browser tabs via the Samvad extension."""
    init_db()
    inserted_or_enriched = 0
    with _connect() as conn:
        for p in posts:
            txt = (p.text or "").strip()
            if len(txt) < 12 and not (p.quoted_text and len(p.quoted_text.strip()) >= 12):
                continue
            post_id = p.id or f"sync-{p.platform.value}-{uuid.uuid4().hex[:8]}"
            clean_url = _normalize_post_url(p.platform, p.url or "")
            new_meta = _pack_post_metadata(p)
            new_urls = list(p.external_urls or [])

            existing_by_id = conn.execute(
                "SELECT id, text, url, external_urls, media_type, metadata, likes, reposts, replies, views FROM user_posts WHERE id = ?",
                (post_id,),
            ).fetchone()

            if existing_by_id:
                old_text = str(existing_by_id["text"] or "")
                old_url = str(existing_by_id["url"] or "")
                old_meta = json.loads(existing_by_id["metadata"] or "{}")
                old_urls = json.loads(existing_by_id["external_urls"] or "[]")
                old_media = old_meta.get("media") if isinstance(old_meta.get("media"), list) else []
                new_media = new_meta.get("media") if isinstance(new_meta.get("media"), list) else []

                better_text = txt if len(txt) > len(old_text) else old_text
                merged_meta = dict(old_meta)
                if len(new_media) > len(old_media):
                    merged_meta["media"] = new_media
                if new_meta.get("_quoted_text") and len(str(new_meta["_quoted_text"])) > len(str(old_meta.get("_quoted_text") or "")):
                    merged_meta["_quoted_text"] = new_meta["_quoted_text"]
                if new_meta.get("_comments") and len(new_meta["_comments"]) > len(old_meta.get("_comments") or []):
                    merged_meta["_comments"] = new_meta["_comments"]
                if new_meta.get("_is_repost"):
                    merged_meta["_is_repost"] = True
                if new_meta.get("_reposted_from") and not old_meta.get("_reposted_from"):
                    merged_meta["_reposted_from"] = new_meta["_reposted_from"]
                for k, v in new_meta.items():
                    if k not in merged_meta and v:
                        merged_meta[k] = v

                merged_urls = list(dict.fromkeys([*old_urls, *new_urls]))
                better_url = clean_url if (clean_url and (not old_url or old_url != _normalize_post_url(p.platform, old_url))) else _normalize_post_url(p.platform, old_url)
                better_media_type = p.media_type if len(new_media) > len(old_media) else (existing_by_id["media_type"] or p.media_type or "text")

                changed = (
                    better_text != old_text
                    or better_url != old_url
                    or merged_meta != old_meta
                    or merged_urls != old_urls
                )
                if changed:
                    conn.execute(
                        """
                        UPDATE user_posts
                        SET text = ?, url = ?, external_urls = ?, media_type = ?, metadata = ?,
                            likes = MAX(likes, ?), reposts = MAX(reposts, ?), replies = MAX(replies, ?), views = MAX(views, ?)
                        WHERE id = ?
                        """,
                        (
                            better_text,
                            better_url,
                            json.dumps(merged_urls),
                            better_media_type,
                            json.dumps(merged_meta),
                            int(p.likes or 0),
                            int(p.reposts or 0),
                            int(p.replies or 0),
                            int(p.views or 0),
                            post_id,
                        ),
                    )
                    inserted_or_enriched += 1
                continue

            existing_by_text = conn.execute("SELECT 1 FROM user_posts WHERE text = ?", (txt,)).fetchone()
            if existing_by_text:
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
                    clean_url,
                    p.created_at or datetime.now(timezone.utc).isoformat(),
                    p.language,
                    json.dumps(new_urls),
                    p.media_type or "text",
                    json.dumps(new_meta),
                    int(p.likes or 0),
                    int(p.reposts or 0),
                    int(p.replies or 0),
                    int(p.views or 0),
                ),
            )
            inserted_or_enriched += 1
    return inserted_or_enriched


def list_user_posts() -> List[RawPost]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM user_posts ORDER BY created_at DESC").fetchall()
    posts: List[RawPost] = []
    for r in rows:
        plat = Platform(r["platform"])
        meta = json.loads(r["metadata"] or "{}")
        quoted_text = meta.get("_quoted_text") or None
        is_repost = bool(meta.get("_is_repost", False))
        reposted_from = meta.get("_reposted_from") or None
        raw_comments = meta.get("_comments") if isinstance(meta.get("_comments"), list) else []
        comments: List[PostComment] = []
        for c in raw_comments:
            if isinstance(c, dict) and c.get("id") and c.get("text"):
                try:
                    comments.append(PostComment(**c))
                except Exception:
                    pass
        posts.append(
            RawPost(
                id=r["id"],
                platform=plat,
                author=r["author"],
                author_handle=r["author_handle"],
                author_verified=False,
                author_followers=0,
                text=r["text"],
                url=_normalize_post_url(plat, r["url"]),
                created_at=r["created_at"],
                language=r["language"],
                is_repost=is_repost,
                reposted_from=reposted_from,
                quoted_text=quoted_text,
                external_urls=json.loads(r["external_urls"] or "[]"),
                media_type=r["media_type"],
                metadata=meta,
                comments=comments,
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
    """Clear the active sleep timer for a post (and any identical-content fingerprint) while retaining view history."""
    init_db()
    past_iso = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with _connect() as conn:
        fp_row = conn.execute("SELECT fingerprint FROM post_fingerprints WHERE post_id = ?", (post_id,)).fetchone()
        cur = conn.execute(
            "UPDATE post_views SET sleep_until = ? WHERE post_id = ?",
            (past_iso, post_id),
        )
        updated = cur.rowcount > 0
        if fp_row and fp_row["fingerprint"]:
            conn.execute(
                """
                UPDATE post_views SET sleep_until = ?
                WHERE post_id IN (SELECT post_id FROM post_fingerprints WHERE fingerprint = ?)
                """,
                (past_iso, fp_row["fingerprint"]),
            )
        return updated


def upsert_post_fingerprints(pairs: List[tuple[str, str]]) -> None:
    """Persist canonical content fingerprints for seen-content deduplication across sleep timers."""
    cleaned = [(pid.strip(), fp.strip()) for pid, fp in pairs if pid and fp]
    if not cleaned:
        return
    init_db()
    with _connect() as conn:
        conn.executemany(
            """
            INSERT INTO post_fingerprints (post_id, fingerprint) VALUES (?, ?)
            ON CONFLICT(post_id) DO UPDATE SET fingerprint = excluded.fingerprint
            """,
            cleaned,
        )


def list_fingerprint_views() -> Dict[str, Dict[str, Any]]:
    """Return latest view/sleep state indexed by canonical content fingerprint."""
    init_db()
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT pf.fingerprint, pv.view_sessions, pv.last_session_id, pv.last_viewed_at, pv.sleep_seconds, pv.sleep_until
            FROM post_fingerprints pf
            JOIN post_views pv ON pv.post_id = pf.post_id
            ORDER BY pv.sleep_until DESC
            """
        ).fetchall()
    result: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        fp = str(r["fingerprint"])
        if fp not in result:
            result[fp] = {
                "view_sessions": int(r["view_sessions"]),
                "last_session_id": r["last_session_id"],
                "last_viewed_at": r["last_viewed_at"],
                "sleep_seconds": int(r["sleep_seconds"]),
                "sleep_until": r["sleep_until"],
            }
    return result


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


def hide_post(post_id: str, fingerprint: str = "") -> Dict[str, Any]:
    """Permanently hide a post (and any identical-content cluster fingerprint) from future feeds."""
    init_db()
    pid = post_id.strip()
    now_iso = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        fp = fingerprint.strip()
        if not fp:
            row = conn.execute("SELECT fingerprint FROM post_fingerprints WHERE post_id = ?", (pid,)).fetchone()
            fp = str(row["fingerprint"]) if row else ""
        conn.execute(
            """
            INSERT INTO hidden_posts (post_id, fingerprint, created_at) VALUES (?, ?, ?)
            ON CONFLICT(post_id) DO UPDATE SET
                fingerprint = CASE WHEN excluded.fingerprint != '' THEN excluded.fingerprint ELSE hidden_posts.fingerprint END,
                created_at = excluded.created_at
            """,
            (pid, fp, now_iso),
        )
        if fp:
            sibs = conn.execute("SELECT post_id FROM post_fingerprints WHERE fingerprint = ?", (fp,)).fetchall()
            for s in sibs:
                conn.execute(
                    """
                    INSERT INTO hidden_posts (post_id, fingerprint, created_at) VALUES (?, ?, ?)
                    ON CONFLICT(post_id) DO UPDATE SET fingerprint = excluded.fingerprint
                    """,
                    (str(s["post_id"]), fp, now_iso),
                )
    return {"post_id": pid, "hidden": True, "fingerprint": fp}


def unhide_post(post_id: str) -> bool:
    """Remove a post (and matching fingerprint entries) from the permanent hide list."""
    init_db()
    pid = post_id.strip()
    with _connect() as conn:
        row = conn.execute("SELECT fingerprint FROM hidden_posts WHERE post_id = ?", (pid,)).fetchone()
        cur = conn.execute("DELETE FROM hidden_posts WHERE post_id = ?", (pid,))
        deleted = cur.rowcount > 0
        fp = str(row["fingerprint"]) if row and row["fingerprint"] else ""
        if fp:
            conn.execute("DELETE FROM hidden_posts WHERE fingerprint = ?", (fp,))
        return deleted


def list_hidden_keys() -> tuple[set[str], set[str]]:
    """Return permanently hidden (post_ids, fingerprints)."""
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT post_id, fingerprint FROM hidden_posts").fetchall()
    hidden_ids = {str(r["post_id"]) for r in rows if r["post_id"]}
    hidden_fps = {str(r["fingerprint"]) for r in rows if r["fingerprint"]}
    return hidden_ids, hidden_fps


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


FLOOD_BASE_TIMEOUT_SECONDS = 900    # 15 minutes on Strike 1
FLOOD_MAX_TIMEOUT_SECONDS = 86400   # 24 hours max cap
FLOOD_STRIKE_DECAY_SECONDS = 86400  # Reset strikes after 24h without flooding


def list_source_rate_limits() -> Dict[str, Dict[str, Any]]:
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM source_rate_limits").fetchall()
    return {
        str(r["source_key"]): {
            "strikes": int(r["strikes"] or 0),
            "cooldown_until": str(r["cooldown_until"] or ""),
            "last_flood_at": str(r["last_flood_at"] or ""),
            "suppressed_total": int(r["suppressed_total"] or 0),
        }
        for r in rows
    }


def record_source_flood(
    source_key: str,
    *,
    suppressed_count: int = 1,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Apply exponential backoff cooldown to a flooding author/source.
    Timeout = min(24h, 15m * 2^(strikes - 1)):
      Strike 1 -> 15m, Strike 2 -> 30m, Strike 3 -> 1h, Strike 4 -> 2h, ..., cap 24h.
    If the source is already in an active cooldown, preserves the current timeout
    without re-escalating strikes on repeated live polls.
    """
    init_db()
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)

    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM source_rate_limits WHERE source_key = ?",
            (source_key,),
        ).fetchone()

        prev_strikes = int(row["strikes"]) if row else 0
        prev_cooldown_str = str(row["cooldown_until"]) if row else ""
        prev_last_str = str(row["last_flood_at"]) if row else ""
        prev_suppressed = int(row["suppressed_total"]) if row else 0

        # If already actively timed out, keep current strike & cooldown window
        if prev_cooldown_str:
            try:
                cd_dt = datetime.fromisoformat(prev_cooldown_str.replace("Z", "+00:00"))
                if cd_dt.tzinfo is None:
                    cd_dt = cd_dt.replace(tzinfo=timezone.utc)
                remaining = int((cd_dt - now_dt).total_seconds())
                if remaining > 0:
                    new_suppressed = prev_suppressed + max(0, suppressed_count)
                    conn.execute(
                        "UPDATE source_rate_limits SET suppressed_total = ? WHERE source_key = ?",
                        (new_suppressed, source_key),
                    )
                    return {
                        "source_key": source_key,
                        "strikes": prev_strikes,
                        "timeout_seconds": remaining,
                        "cooldown_until": prev_cooldown_str,
                        "already_timed_out": True,
                    }
            except Exception:
                pass

        # Decay old strikes if the source stayed quiet for > 24h since last flood
        if prev_last_str:
            try:
                last_dt = datetime.fromisoformat(prev_last_str.replace("Z", "+00:00"))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                if (now_dt - last_dt).total_seconds() >= FLOOD_STRIKE_DECAY_SECONDS:
                    prev_strikes = 0
            except Exception:
                pass

        strikes = prev_strikes + 1
        timeout_seconds = min(
            FLOOD_MAX_TIMEOUT_SECONDS,
            int(FLOOD_BASE_TIMEOUT_SECONDS * (2 ** (strikes - 1))),
        )
        cooldown_until = (now_dt + timedelta(seconds=timeout_seconds)).isoformat()
        now_iso = now_dt.isoformat()
        new_suppressed = prev_suppressed + max(0, suppressed_count)

        conn.execute(
            """
            INSERT INTO source_rate_limits (source_key, strikes, cooldown_until, last_flood_at, suppressed_total)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                strikes = excluded.strikes,
                cooldown_until = excluded.cooldown_until,
                last_flood_at = excluded.last_flood_at,
                suppressed_total = excluded.suppressed_total
            """,
            (source_key, strikes, cooldown_until, now_iso, new_suppressed),
        )

    return {
        "source_key": source_key,
        "strikes": strikes,
        "timeout_seconds": timeout_seconds,
        "cooldown_until": cooldown_until,
        "already_timed_out": False,
    }


def clear_source_rate_limit(source_key: str) -> None:
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM source_rate_limits WHERE source_key = ?", (source_key,))


def reset_stale_flood_lockouts_once() -> None:
    """One-time reset of legacy runaway flood lockouts caused by strict RSS/SDK caps."""
    init_db()
    migration_key = "migration:flood_limits_v2"
    with _connect() as conn:
        done = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (migration_key,),
        ).fetchone()
        if done:
            return
        conn.execute(
            "DELETE FROM source_rate_limits WHERE strikes >= 2 OR source_key LIKE 'rss:%' OR source_key LIKE 'facebook:%'"
        )
        conn.execute(
            """
            INSERT INTO app_settings (key, value, updated_at)
            VALUES (?, 'done', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (migration_key, datetime.now(timezone.utc).isoformat()),
        )


def get_cached_translation(cache_key: str) -> Optional[Tuple[str, str]]:
    init_db()
    with _connect() as conn:
        row = conn.execute(
            "SELECT translated_text, engine FROM translation_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if not row:
            return None
        return str(row["translated_text"]), str(row["engine"])


def save_cached_translation(cache_key: str, translated_text: str, engine: str) -> None:
    init_db()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO translation_cache (cache_key, translated_text, engine, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                translated_text = excluded.translated_text,
                engine = excluded.engine,
                updated_at = excluded.updated_at
            """,
            (cache_key, translated_text, engine, datetime.now(timezone.utc).isoformat()),
        )


def get_cached_fact_refinement(
    cache_key: str,
) -> Optional[Tuple[int, str, List[str], str, bool, List[Dict[str, str]]]]:
    init_db()
    with _connect() as conn:
        row = conn.execute(
            "SELECT score, summary, claims_json, engine, grounded, sources_json FROM llm_fact_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if not row:
            return None
        try:
            claims = json.loads(row["claims_json"] or "[]")
        except Exception:
            claims = []
        try:
            sources = json.loads(row["sources_json"] or "[]")
        except Exception:
            sources = []
        return (
            int(row["score"]),
            str(row["summary"]),
            [str(c) for c in claims],
            str(row["engine"]),
            bool(row["grounded"]),
            [s for s in sources if isinstance(s, dict)],
        )


def save_cached_fact_refinement(
    cache_key: str,
    score: int,
    summary: str,
    claims: List[str],
    engine: str,
    grounded: bool,
    sources: List[Dict[str, str]],
) -> None:
    init_db()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO llm_fact_cache (cache_key, score, summary, claims_json, engine, grounded, sources_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                score = excluded.score,
                summary = excluded.summary,
                claims_json = excluded.claims_json,
                engine = excluded.engine,
                grounded = excluded.grounded,
                sources_json = excluded.sources_json,
                updated_at = excluded.updated_at
            """,
            (
                cache_key,
                int(score),
                summary,
                json.dumps(claims),
                engine,
                1 if grounded else 0,
                json.dumps(sources),
                datetime.now(timezone.utc).isoformat(),
            ),
        )


def clear_llm_caches() -> None:
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM translation_cache")
        conn.execute("DELETE FROM llm_fact_cache")
