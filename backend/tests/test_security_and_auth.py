from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.ratelimit import clear_rate_limits
from app.services.store import init_db, list_bookmarks, list_oauth_tokens


class TestSecurityAndMultiUser(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._prev_db = os.environ.get("SAMVAD_DB_PATH")
        self._prev_signup = os.environ.get("ALLOW_PUBLIC_SIGNUP")
        self._prev_admin_pw = os.environ.get("ADMIN_PASSWORD")
        os.environ["SAMVAD_DB_PATH"] = str(Path(self._tmpdir.name) / "security_test.db")
        os.environ["ALLOW_PUBLIC_SIGNUP"] = "true"
        clear_rate_limits()

    def tearDown(self) -> None:
        if self._prev_db is None:
            os.environ.pop("SAMVAD_DB_PATH", None)
        else:
            os.environ["SAMVAD_DB_PATH"] = self._prev_db
        if self._prev_signup is None:
            os.environ.pop("ALLOW_PUBLIC_SIGNUP", None)
        else:
            os.environ["ALLOW_PUBLIC_SIGNUP"] = self._prev_signup
        if self._prev_admin_pw is None:
            os.environ.pop("ADMIN_PASSWORD", None)
        else:
            os.environ["ADMIN_PASSWORD"] = self._prev_admin_pw
        clear_rate_limits()
        self._tmpdir.cleanup()

    def test_anonymous_read_only_and_mutation_401(self) -> None:
        client = TestClient(app)
        me = client.get("/api/auth/me")
        self.assertEqual(me.status_code, 200)
        self.assertFalse(me.json()["authenticated"])

        # Public feed remains readable anonymously
        feed = client.post("/api/feed/process", json={"include_demo": True, "include_live": False})
        self.assertEqual(feed.status_code, 200)
        self.assertGreater(len(feed.json()["original_posts"]), 0)

        # All mutating / personal endpoints require auth (401)
        self.assertEqual(client.post("/api/posts/compose", json={"text": "Original test post with details"}).status_code, 401)
        self.assertEqual(client.post("/api/posts/th-101/bookmark").status_code, 401)
        self.assertEqual(client.post("/api/posts/th-101/hide").status_code, 401)
        self.assertEqual(client.delete("/api/posts/th-101/hide").status_code, 401)
        self.assertEqual(client.post("/api/posts/th-101/view", json={"session_id": "s1"}).status_code, 401)
        self.assertEqual(client.post("/api/oauth/x/disconnect").status_code, 401)
        self.assertEqual(client.post("/api/feed/ingest", json={"posts": []}).status_code, 401)

    def test_multi_user_isolation_and_extension_bearer_token(self) -> None:
        client_a = TestClient(app)
        client_b = TestClient(app)
        client_anon = TestClient(app)

        reg_a = client_a.post(
            "/api/auth/register",
            json={"username": "alice", "email": "alice@example.com", "password": "alicepassword123", "display_name": "Alice"},
        )
        self.assertEqual(reg_a.status_code, 200)
        self.assertEqual(reg_a.json()["user"]["username"], "alice")

        reg_b = client_b.post(
            "/api/auth/register",
            json={"username": "bob", "email": "bob@example.com", "password": "bobpassword123", "display_name": "Bob"},
        )
        self.assertEqual(reg_b.status_code, 200)

        # Alice bookmarks ms-201, hides th-101, connects Threads token, and syncs a private X post via Bearer token
        self.assertEqual(client_a.post("/api/posts/ms-201/bookmark").status_code, 200)
        self.assertEqual(client_a.post("/api/posts/th-101/hide").status_code, 200)
        self.assertEqual(
            client_a.post("/api/oauth/threads/token", json={"access_token": "alice-tok", "account": "@alice_th"}).status_code,
            200,
        )

        # Issue personal sync token for Alice and ingest via pure Bearer auth (no cookies!)
        tok_resp = client_a.post("/api/auth/tokens", json={"label": "Alice Chrome"})
        self.assertEqual(tok_resp.status_code, 200)
        raw_token = tok_resp.json()["token"]
        token_id = tok_resp.json()["id"]
        self.assertTrue(raw_token.startswith("sv_"))

        ext_client = TestClient(app)
        ingest_resp = ext_client.post(
            "/api/feed/ingest",
            headers={"Authorization": f"Bearer {raw_token}"},
            json={
                "posts": [
                    {
                        "id": "priv-x-777",
                        "platform": "x",
                        "author": "Private Timeline Author",
                        "author_handle": "@privtimeline",
                        "text": "Alice private synced timeline update with official report https://arxiv.org/abs/2612.99999",
                        "external_urls": ["https://arxiv.org/abs/2612.99999"],
                    }
                ]
            },
        )
        self.assertEqual(ingest_resp.status_code, 200)
        self.assertEqual(ingest_resp.json()["ingested"], 1)

        # Alice sees her private synced post, her bookmark, her OAuth status, and has th-101 hidden
        feed_a = client_a.post("/api/feed/process", json={"include_demo": True, "include_live": False}).json()
        ids_a = {p["id"]: p for p in feed_a["original_posts"]}
        self.assertIn("priv-x-777", ids_a)
        self.assertNotIn("th-101", ids_a)
        self.assertTrue(ids_a["ms-201"]["bookmarked"])
        self.assertTrue(client_a.get("/api/oauth/status").json()["threads"]["connected"])

        # Bob does NOT see Alice's private synced post, bookmark, hidden filter, or OAuth account
        feed_b = client_b.post("/api/feed/process", json={"include_demo": True, "include_live": False}).json()
        ids_b = {p["id"]: p for p in feed_b["original_posts"]}
        self.assertNotIn("priv-x-777", ids_b)
        self.assertIn("th-101", ids_b)
        self.assertFalse(ids_b["ms-201"]["bookmarked"])
        self.assertEqual(client_b.get("/api/oauth/status").json(), {})

        # Anonymous visitor also sees zero private data
        feed_anon = client_anon.post("/api/feed/process", json={"include_demo": True, "include_live": False}).json()
        ids_anon = {p["id"] for p in feed_anon["original_posts"]}
        self.assertNotIn("priv-x-777", ids_anon)
        self.assertIn("th-101", ids_anon)
        self.assertEqual(client_anon.get("/api/oauth/status").json(), {})

        # Revoking Alice's sync token blocks further extension ingests with 401
        rev = client_a.delete(f"/api/auth/tokens/{token_id}")
        self.assertEqual(rev.status_code, 200)
        self.assertTrue(rev.json()["revoked"])
        blocked = ext_client.post(
            "/api/feed/ingest",
            headers={"Authorization": f"Bearer {raw_token}"},
            json={"posts": []},
        )
        self.assertEqual(blocked.status_code, 401)

    def test_cors_allowlist_security_headers_and_rate_limit(self) -> None:
        client = TestClient(app)

        # Security headers on HTML and API
        html_resp = client.get("/")
        self.assertEqual(html_resp.status_code, 200)
        self.assertEqual(html_resp.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(html_resp.headers.get("x-frame-options"), "DENY")
        self.assertEqual(html_resp.headers.get("referrer-policy"), "strict-origin-when-cross-origin")
        self.assertIn("default-src 'self'", html_resp.headers.get("content-security-policy", ""))

        # CORS allows sam-vaad.online and chrome-extension://, rejects untrusted third-party origin
        ok_cors = client.options(
            "/api/health",
            headers={"Origin": "https://sam-vaad.online", "Access-Control-Request-Method": "GET"},
        )
        self.assertEqual(ok_cors.headers.get("access-control-allow-origin"), "https://sam-vaad.online")

        ext_origin = "chrome-extension://" + ("a" * 32)
        ext_cors = client.options(
            "/api/feed/ingest",
            headers={"Origin": ext_origin, "Access-Control-Request-Method": "POST"},
        )
        self.assertEqual(ext_cors.headers.get("access-control-allow-origin"), ext_origin)

        bad_cors = client.options(
            "/api/health",
            headers={"Origin": "https://evil-attacker.example", "Access-Control-Request-Method": "GET"},
        )
        self.assertIsNone(bad_cors.headers.get("access-control-allow-origin"))

        # Brute-force auth login rate limit triggers 429 + Retry-After after 10 attempts
        for _ in range(10):
            r = client.post("/api/auth/login", json={"identifier": "nobody", "password": "wrongpassword"})
            self.assertEqual(r.status_code, 401)
        throttled = client.post("/api/auth/login", json={"identifier": "nobody", "password": "wrongpassword"})
        self.assertEqual(throttled.status_code, 429)
        self.assertIn("retry-after", throttled.headers)

    def test_disable_public_signup_and_legacy_db_migration(self) -> None:
        # Simulate pre-multiuser single-user SQLite DB
        db_file = Path(os.environ["SAMVAD_DB_PATH"])
        with sqlite3.connect(str(db_file)) as conn:
            conn.executescript(
                """
                CREATE TABLE user_posts (
                    id TEXT PRIMARY KEY, platform TEXT NOT NULL, author TEXT NOT NULL,
                    author_handle TEXT NOT NULL, text TEXT NOT NULL, url TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL, language TEXT, external_urls TEXT NOT NULL DEFAULT '[]',
                    media_type TEXT NOT NULL DEFAULT 'text', metadata TEXT NOT NULL DEFAULT '{}',
                    likes INTEGER NOT NULL DEFAULT 0, reposts INTEGER NOT NULL DEFAULT 0,
                    replies INTEGER NOT NULL DEFAULT 0, views INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE bookmarks (post_id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
                CREATE TABLE followed_authors (author_handle TEXT PRIMARY KEY, created_at TEXT NOT NULL);
                CREATE TABLE post_views (
                    post_id TEXT PRIMARY KEY, view_sessions INTEGER NOT NULL DEFAULT 0,
                    last_session_id TEXT NOT NULL DEFAULT '', last_viewed_at TEXT NOT NULL,
                    sleep_seconds INTEGER NOT NULL DEFAULT 0, sleep_until TEXT NOT NULL
                );
                CREATE TABLE hidden_posts (post_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
                CREATE TABLE oauth_tokens (
                    provider TEXT PRIMARY KEY, access_token TEXT NOT NULL, refresh_token TEXT NOT NULL DEFAULT '',
                    expires_at REAL NOT NULL DEFAULT 0, account TEXT NOT NULL DEFAULT '',
                    instance TEXT NOT NULL DEFAULT '', token_kind TEXT NOT NULL DEFAULT 'long_lived',
                    updated_at TEXT NOT NULL
                );
                INSERT INTO bookmarks (post_id, created_at) VALUES ('legacy-bm-1', '2026-12-20T00:00:00Z');
                INSERT INTO oauth_tokens (provider, access_token, updated_at) VALUES ('x', 'legacy-x-tok', '2026-12-20T00:00:00Z');
                """
            )
        init_db()
        self.assertIn("legacy-bm-1", list_bookmarks(user_id="owner"))
        self.assertIn("x", list_oauth_tokens(user_id="owner"))

        # Verify ALLOW_PUBLIC_SIGNUP=false blocks new registrations
        os.environ["ALLOW_PUBLIC_SIGNUP"] = "false"
        client = TestClient(app)
        denied = client.post("/api/auth/register", json={"username": "newbie", "password": "strongpassword123"})
        self.assertEqual(denied.status_code, 403)


if __name__ == "__main__":
    unittest.main()
