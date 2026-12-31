from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402
from app.schemas import AIConfig, Platform  # noqa: E402
from app.services.connectors import (  # noqa: E402
    _RSS_SITE_CACHE,
    _parse_xml_feed_items,
    fetch_bluesky_posts_with_status,
    fetch_facebook_posts_with_status,
    fetch_instagram_posts_with_status,
    fetch_mastodon_posts_with_status,
    fetch_reddit_posts_with_status,
    fetch_rss_posts_with_status,
    fetch_threads_posts_with_status,
    fetch_x_posts_with_status,
    get_global_content_sites,
)
from app.services.oauth import (  # noqa: E402
    _PENDING,
    account_status,
    create_authorization,
    ensure_fresh_access_token,
    exchange_authorization,
)
from app.services.store import get_oauth_token_row, upsert_oauth_token  # noqa: E402


class _FakeResp:
    def __init__(self, status_code: int, json_data=None, text: str = "") -> None:
        self.status_code = status_code
        self._json = json_data
        self.text = text

    def json(self):
        return self._json


class TestConnectors(unittest.TestCase):
    def test_oauth_provider_separation(self) -> None:
        prev_meta = os.environ.get("META_APP_ID")
        prev_threads = os.environ.get("THREADS_APP_ID")
        try:
            os.environ["META_APP_ID"] = "meta-123"
            os.environ["THREADS_APP_ID"] = "threads-456"
            th_url, _ = create_authorization("threads")
            fb_url, _ = create_authorization("facebook")
            self.assertTrue(th_url.startswith("https://threads.net/oauth/authorize"))
            self.assertIn("threads_basic", th_url)
            self.assertTrue(fb_url.startswith("https://www.facebook.com/v21.0/dialog/oauth"))
            self.assertNotIn("threads_basic", fb_url)
            self.assertNotIn("instagram_basic", fb_url)
        finally:
            if prev_meta is None:
                os.environ.pop("META_APP_ID", None)
            else:
                os.environ["META_APP_ID"] = prev_meta
            if prev_threads is None:
                os.environ.pop("THREADS_APP_ID", None)
            else:
                os.environ["THREADS_APP_ID"] = prev_threads

    def test_threads_facebook_instagram_use_meta_token_and_report_needs_auth(self) -> None:
        posts_no_auth, status_no_auth = asyncio.run(fetch_threads_posts_with_status(None))
        self.assertEqual(posts_no_auth, [])
        self.assertEqual(status_no_auth["status"], "needs_auth")

        async def fake_get(self, url, params=None, headers=None):
            if "graph.threads.net" in url:
                return _FakeResp(200, {
                    "data": [{
                        "id": "t1",
                        "text": "Threads original research post https://arxiv.org/abs/2601.0001",
                        "username": "lab_threads",
                        "permalink": "https://threads.net/@lab_threads/post/t1",
                        "media_type": "IMAGE",
                        "media_url": "https://example.com/chart.png",
                        "is_quote_post": False,
                    }]
                })
            if "graph.facebook.com/v21.0/me/posts" in url:
                return _FakeResp(200, {
                    "data": [{
                        "id": "fb1",
                        "message": "Meta Graph FB verified update https://europa.eu/data",
                        "permalink_url": "https://facebook.com/post/fb1",
                    }]
                })
            if "graph.facebook.com/v21.0/me/accounts" in url:
                return _FakeResp(200, {"data": [{"instagram_business_account": {"id": "ig99", "username": "ig_science"}}]})
            if "graph.facebook.com/v21.0/ig99/media" in url:
                return _FakeResp(200, {
                    "data": [{
                        "id": "igm1",
                        "caption": "Instagram spectroscopy result",
                        "media_type": "IMAGE",
                        "media_url": "https://example.com/ig.jpg",
                        "permalink": "https://instagram.com/p/igm1/",
                    }]
                })
            return _FakeResp(404, {})

        cfg = AIConfig(meta_access_token="meta-tok-xyz")
        with patch.object(httpx.AsyncClient, "get", fake_get):
            th_posts, th_st = asyncio.run(fetch_threads_posts_with_status(cfg))
            fb_posts, fb_st = asyncio.run(fetch_facebook_posts_with_status(cfg))
            ig_posts, ig_st = asyncio.run(fetch_instagram_posts_with_status(cfg))

        self.assertEqual(th_st["status"], "ok")
        self.assertEqual(len(th_posts), 1)
        self.assertEqual(th_posts[0].media_type, "image")
        self.assertEqual(fb_st["status"], "ok")
        self.assertEqual(fb_posts[0].platform, Platform.FACEBOOK)
        self.assertEqual(ig_st["status"], "ok")
        self.assertEqual(ig_posts[0].author_handle, "@ig_science")

    def test_reddit_json_and_atom_fallback_on_429(self) -> None:
        # 1. JSON mode extracts likes, replies, crosspost flag, and unescapes HTML
        async def fake_json_get(self, url, params=None, headers=None):
            return _FakeResp(200, {
                "data": {
                    "children": [{
                        "data": {
                            "id": "abc123",
                            "title": "Fusion &amp; Grid Study 2026",
                            "selftext": "Measured 19.2% gain.",
                            "author": "physicist",
                            "permalink": "/r/science/comments/abc123",
                            "url_overridden_by_dest": "https://nature.com/articles/fusion2026",
                            "score": 410,
                            "num_comments": 55,
                            "crosspost_parent_list": [{"id": "parent1"}],
                        }
                    }]
                }
            })

        with patch.object(httpx.AsyncClient, "get", fake_json_get):
            posts, st = asyncio.run(fetch_reddit_posts_with_status("fusion"))
        self.assertEqual(st["mode"], "json")
        self.assertEqual(posts[0].likes, 410)
        self.assertEqual(posts[0].replies, 55)
        self.assertTrue(posts[0].is_repost)
        self.assertIn("Fusion & Grid Study 2026", posts[0].text)

        # 2. 429 on JSON seamlessly falls back to Reddit Atom RSS
        atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <entry>
            <title>Open Battery Benchmark 2026</title>
            <link href="https://www.reddit.com/r/science/comments/xyz"/>
            <author><name>/u/chem_eng</name></author>
            <content type="html">&lt;a href="https://github.com/open-battery"&gt;repo&lt;/a&gt; Full benchmark data</content>
          </entry>
        </feed>"""

        async def fake_429_then_atom(self, url, params=None, headers=None):
            if ".json" in url:
                return _FakeResp(429, {})
            return _FakeResp(200, text=atom_xml)

        with patch.object(httpx.AsyncClient, "get", fake_429_then_atom):
            fb_posts, fb_st = asyncio.run(fetch_reddit_posts_with_status("battery"))
        self.assertEqual(fb_st["mode"], "atom-fallback")
        self.assertEqual(len(fb_posts), 1)
        self.assertIn("https://github.com/open-battery", fb_posts[0].external_urls)

    def test_bluesky_facets_and_mastodon_reblog_attribution(self) -> None:
        async def fake_bsky_get(self, url, params=None, headers=None):
            return _FakeResp(200, {
                "feed": [{
                    "post": {
                        "uri": "at://did:plc:123/app.bsky.feed.post/p9",
                        "author": {"handle": "alice.bsky.social", "displayName": "Alice"},
                        "record": {
                            "text": "New paper at arxiv.org/abs/2612...",
                            "facets": [{"features": [{"uri": "https://arxiv.org/abs/2612.99999"}]}],
                        },
                        "likeCount": 42,
                    },
                    "reason": {"$type": "app.bsky.feed.defs#reasonRepost"},
                }]
            })

        with patch.object(httpx.AsyncClient, "get", fake_bsky_get):
            b_posts, b_st = asyncio.run(fetch_bluesky_posts_with_status(""))
        self.assertEqual(b_st["status"], "ok")
        self.assertTrue(b_posts[0].is_repost)
        self.assertIn("https://arxiv.org/abs/2612.99999", b_posts[0].external_urls)

        async def fake_masto_get(self, url, params=None, headers=None):
            return _FakeResp(200, [{
                "id": "wrap-1",
                "content": "",
                "account": {"acct": "booster_bot"},
                "reblog": {
                    "id": "orig-99",
                    "content": '<p>Calibrated sensor report <a href="https://esa.int/report">link</a></p>',
                    "account": {"acct": "esa_official", "display_name": "ESA", "followers_count": 50000},
                    "url": "https://mastodon.social/@esa_official/orig-99",
                    "favourites_count": 120,
                    "reblogs_count": 30,
                    "replies_count": 5,
                    "media_attachments": [{"type": "image", "url": "https://esa.int/img.png"}],
                },
            }])

        with patch.object(httpx.AsyncClient, "get", fake_masto_get):
            m_posts, m_st = asyncio.run(fetch_mastodon_posts_with_status("space"))
        self.assertEqual(m_st["status"], "ok")
        self.assertEqual(m_posts[0].author, "ESA")
        self.assertTrue(m_posts[0].is_repost)
        self.assertEqual(m_posts[0].reposted_from, "@booster_bot")
        self.assertEqual(m_posts[0].media_type, "image")
        self.assertIn("https://esa.int/report", m_posts[0].external_urls)

    def test_video_extraction_for_bluesky_mastodon_gifv_and_reddit_hls(self) -> None:
        async def fake_bsky_video(self, url, params=None, headers=None):
            return _FakeResp(200, {
                "feed": [{
                    "post": {
                        "uri": "at://did:plc:999/app.bsky.feed.post/vid1",
                        "author": {"handle": "vidlab.bsky.social", "displayName": "VidLab"},
                        "record": {"text": "Cryogenic plume test captured at 1000fps."},
                        "embed": {
                            "$type": "app.bsky.embed.video#view",
                            "playlist": "https://video.cdn.bsky.app/hls/did:plc:999/vid1/playlist.m3u8",
                            "thumbnail": "https://video.cdn.bsky.app/hls/did:plc:999/vid1/thumbnail.jpg",
                            "alt": "Cryogenic plume clip",
                        },
                        "likeCount": 14,
                    },
                }]
            })

        with patch.object(httpx.AsyncClient, "get", fake_bsky_video):
            b_posts, _ = asyncio.run(fetch_bluesky_posts_with_status(""))
        self.assertEqual(b_posts[0].media_type, "video")
        self.assertEqual(b_posts[0].metadata["media"][0]["url"], "https://video.cdn.bsky.app/hls/did:plc:999/vid1/playlist.m3u8")

        async def fake_masto_gifv(self, url, params=None, headers=None):
            return _FakeResp(200, [
                {
                    "id": "gifv-1",
                    "content": "<p>Fluid simulation loop</p>",
                    "account": {"acct": "simlab", "display_name": "SimLab"},
                    "url": "https://mastodon.social/@simlab/gifv-1",
                    "media_attachments": [
                        {
                            "type": "gifv",
                            "url": "https://files.mastodon.social/media_attachments/files/1/original/loop.mp4",
                            "preview_url": "https://files.mastodon.social/media_attachments/files/1/small/loop.png",
                        }
                    ],
                },
                {
                    "id": "mp4-card-2",
                    "content": "<p>Blender viewport render clip</p>",
                    "account": {"acct": "bazza", "display_name": "Bazza"},
                    "url": "https://mograph.social/@bazza/mp4-card-2",
                    "card": {
                        "url": "https://files.mastodon.social/cache/media_attachments/files/2/original/clip.mp4",
                        "title": "Render clip",
                    },
                },
            ])

        with patch.object(httpx.AsyncClient, "get", fake_masto_gifv):
            m_posts, _ = asyncio.run(fetch_mastodon_posts_with_status("fluid"))
        self.assertEqual(m_posts[0].media_type, "video")
        self.assertTrue(m_posts[0].metadata["media"][0].get("loop"))
        self.assertEqual(m_posts[1].media_type, "video")
        self.assertEqual(m_posts[1].metadata["media"][0]["url"].endswith(".mp4"), True)

        async def fake_reddit_hls(self, url, params=None, headers=None):
            return _FakeResp(200, {
                "data": {
                    "children": [{
                        "data": {
                            "id": "rvid1",
                            "title": "Rocket static fire test",
                            "author": "aerospace_dev",
                            "permalink": "/r/space/comments/rvid1/test/",
                            "is_video": True,
                            "thumbnail": "default",
                            "secure_media": {
                                "reddit_video": {
                                    "hls_url": "https://v.redd.it/abc123/HLSPlaylist.m3u8?a=1",
                                    "fallback_url": "https://v.redd.it/abc123/DASH_720.mp4?source=fallback",
                                }
                            },
                            "score": 45,
                            "num_comments": 4,
                        }
                    }]
                }
            })

        with patch.object(httpx.AsyncClient, "get", fake_reddit_hls):
            r_posts, _ = asyncio.run(fetch_reddit_posts_with_status("rocket"))
        self.assertEqual(r_posts[0].media_type, "video")
        self.assertIn("HLSPlaylist.m3u8", r_posts[0].metadata["media"][0]["url"])
        self.assertEqual(r_posts[0].metadata["media"][0]["thumbnail"], "")

        # Multi-resolution RSS media tags for the same photo must collapse to 1 highest-resolution image
        guardian_xml = """<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
          <channel><title>World News</title>
            <item>
              <title>Hospital daycare centre opens</title>
              <link>https://www.theguardian.com/world/2026/dec/27/daycare</link>
              <description>A daycare centre operated by a top maternity hospital.</description>
              <media:content width="140" url="https://i.guim.co.uk/img/media/abc123/0_0_2000_1600/master/2000.jpg?width=140&amp;quality=85&amp;s=aaa" />
              <media:content width="460" url="https://i.guim.co.uk/img/media/abc123/0_0_2000_1600/master/2000.jpg?width=460&amp;quality=85&amp;s=bbb" />
              <media:content width="700" url="https://i.guim.co.uk/img/media/abc123/0_0_2000_1600/master/2000.jpg?width=700&amp;quality=85&amp;s=ccc" />
            </item>
          </channel>
        </rss>"""
        parsed_rss = _parse_xml_feed_items(guardian_xml, platform=Platform.RSS, default_author="The Guardian", limit=5)
        self.assertEqual(len(parsed_rss), 1)
        rss_imgs = parsed_rss[0].metadata.get("media", [])
        self.assertEqual(len(rss_imgs), 1)
        self.assertIn("width=700", rss_imgs[0]["url"])

        # Unsigned BBC 240px RSS thumbnail upgrades to crisp 976px original resolution
        bbc_xml = """<?xml version="1.0" encoding="utf-8"?>
        <rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
          <channel><title>BBC World</title>
            <item>
              <title>Ocean sensor array deployed</title>
              <link>https://www.bbc.com/news/articles/sensor-array</link>
              <description>Deep-ocean array begins continuous telemetry.</description>
              <media:thumbnail width="240" height="135" url="https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/780b/live/sample.jpg" />
            </item>
          </channel>
        </rss>"""
        parsed_bbc = _parse_xml_feed_items(bbc_xml, platform=Platform.RSS, default_author="BBC World", limit=5)
        self.assertIn("/ace/standard/976/", parsed_bbc[0].metadata["media"][0]["url"])

    def test_x_connector_expands_urls_and_connectors_status_endpoint(self) -> None:
        prev_x = os.environ.get("X_BEARER_TOKEN")
        try:
            os.environ["X_BEARER_TOKEN"] = "bearer-test"

            async def fake_x_get(self, url, params=None, headers=None):
                return _FakeResp(200, {
                    "data": [{
                        "id": "999",
                        "text": "Benchmark released https://t.co/abc123",
                        "author_id": "u1",
                        "entities": {"urls": [{"expanded_url": "https://arxiv.org/abs/2612.11111"}]},
                        "public_metrics": {"like_count": 50, "retweet_count": 10, "reply_count": 3, "impression_count": 900},
                    }],
                    "includes": {"users": [{"id": "u1", "name": "Research Lab", "username": "rlab", "verified": True}]},
                })

            with patch.object(httpx.AsyncClient, "get", fake_x_get):
                x_posts, x_st = asyncio.run(fetch_x_posts_with_status(query="benchmark"))
            self.assertEqual(x_st["status"], "ok")
            self.assertEqual(x_posts[0].external_urls, ["https://arxiv.org/abs/2612.11111"])
            self.assertEqual(x_posts[0].views, 900)

            client = TestClient(app)
            st_resp = client.get("/api/connectors/status")
            self.assertEqual(st_resp.status_code, 200)
            body = st_resp.json()
            self.assertTrue(body["reddit"]["ready"])
            self.assertTrue(body["x"]["ready"])
        finally:
            if prev_x is None:
                os.environ.pop("X_BEARER_TOKEN", None)
            else:
                os.environ["X_BEARER_TOKEN"] = prev_x

    def test_fast_user_auth_routes_bluesky_mastodon_token_and_popup_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "auth_test.db")
            try:
                from app.services.ratelimit import clear_rate_limits
                clear_rate_limits()
                client = TestClient(app)
                reg = client.post(
                    "/api/auth/register",
                    json={"username": "authtester", "password": "strongpassword123"},
                )
                self.assertEqual(reg.status_code, 200)
                test_uid = reg.json()["user"]["id"]

                # 1. Direct token connect + disconnect persisted in SQLite
                tok_resp = client.post(
                    "/api/oauth/threads/token",
                    json={"access_token": "th-user-tok", "account": "@reader"},
                )
                self.assertEqual(tok_resp.status_code, 200)
                self.assertTrue(tok_resp.json()["connected"])
                self.assertTrue(tok_resp.json()["long_lived"])
                st = client.get("/api/oauth/status").json()
                self.assertTrue(st["threads"]["connected"])
                self.assertTrue(st["threads"]["long_lived"])

                disc = client.post("/api/oauth/threads/disconnect")
                self.assertEqual(disc.status_code, 200)
                self.assertNotIn("threads", client.get("/api/oauth/status").json())

                # 2. Bluesky handle + app password session login + refreshSession auto-refresh
                async def fake_post(self, url, json=None, data=None, headers=None, auth=None):
                    if "com.atproto.server.createSession" in url:
                        return _FakeResp(200, {"accessJwt": "jwt-123", "refreshJwt": "ref-1", "handle": "sugu.bsky.social", "did": "did:plc:abc"})
                    if "com.atproto.server.refreshSession" in url:
                        return _FakeResp(200, {"accessJwt": "jwt-refreshed", "refreshJwt": "ref-2"})
                    if "api/v1/apps" in url:
                        return _FakeResp(200, {"client_id": "cid-1", "client_secret": "csec-1"})
                    return _FakeResp(404, {})

                with patch.object(httpx.AsyncClient, "post", fake_post):
                    bs_resp = client.post("/api/oauth/bluesky/session", json={"identifier": "@sugu.bsky.social", "app_password": "abcd"})
                    self.assertEqual(bs_resp.status_code, 200)
                    self.assertEqual(bs_resp.json()["account"], "@sugu.bsky.social")
                    # Force near-expiry and verify auto-refresh secures new accessJwt
                    upsert_oauth_token(
                        "bluesky",
                        access_token="jwt-123",
                        refresh_token="ref-1",
                        expires_at=time.time() + 60,
                        account="@sugu.bsky.social",
                        token_kind="auto_refresh_session",
                        user_id=test_uid,
                    )
                    refreshed = asyncio.run(ensure_fresh_access_token("bluesky", user_id=test_uid))
                    self.assertEqual(refreshed, "jwt-refreshed")
                    client.post("/api/oauth/bluesky/disconnect")

                    # 3. Mastodon zero-config dynamic OAuth redirect
                    m_resp = client.get("/api/oauth/mastodon/connect?instance=fosstodon.org", follow_redirects=False)
                    self.assertEqual(m_resp.status_code, 302)
                    self.assertTrue(m_resp.headers["location"].startswith("https://fosstodon.org/oauth/authorize"))

                # 4. Popup callback returns postMessage HTML + /connect shows login setup form when unconfigured
                cb = client.get("/api/oauth/x/callback?error=access_denied")
                self.assertEqual(cb.status_code, 200)
                self.assertIn("samvad_oauth_done", cb.text)

                prev_xcid = os.environ.pop("X_CLIENT_ID", None)
                try:
                    setup_page = client.get("/api/oauth/x/connect")
                    self.assertEqual(setup_page.status_code, 200)
                    self.assertIn("X isn't available yet", setup_page.text)
                    self.assertNotIn("Client Secret", setup_page.text)

                    # Verify X app-config routes to x.com/i/oauth2/authorize with exact redirect_uri
                    x_cfg_resp = client.post(
                        "/api/oauth/x/app-config",
                        data={
                            "client_id": "xcid-99",
                            "client_secret": "xsec-99",
                            "redirect_uri": "https://localhost:8000/api/oauth/x/callback",
                        },
                        follow_redirects=False,
                    )
                    self.assertEqual(x_cfg_resp.status_code, 302)
                    self.assertTrue(x_cfg_resp.headers["location"].startswith("https://x.com/i/oauth2/authorize"))
                    self.assertIn("localhost%3A8000", x_cfg_resp.headers["location"])
                finally:
                    if prev_xcid is not None:
                        os.environ["X_CLIENT_ID"] = prev_xcid

                # 5. Chrome Extension zero-OAuth tab sync endpoint
                ing_resp = client.post(
                    "/api/feed/ingest",
                    json={
                        "posts": [
                            {
                                "id": "sync-x-1",
                                "platform": "x",
                                "author": "X Author",
                                "author_handle": "@xauthor",
                                "text": "Synced directly from logged-in X tab with primary source https://arxiv.org/abs/2612.22222",
                                "external_urls": ["https://arxiv.org/abs/2612.22222"],
                            }
                        ]
                    },
                )
                self.assertEqual(ing_resp.status_code, 200)
                self.assertEqual(ing_resp.json()["ingested"], 1)
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db

    def test_meta_and_threads_exchange_upgrade_to_60_day_long_lived_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            prev_mid = os.environ.get("META_APP_ID")
            prev_msec = os.environ.get("META_APP_SECRET")
            prev_tid = os.environ.get("THREADS_APP_ID")
            prev_tsec = os.environ.get("THREADS_APP_SECRET")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "ll_test.db")
            os.environ["META_APP_ID"] = "m-id"
            os.environ["META_APP_SECRET"] = "m-sec"
            os.environ["THREADS_APP_ID"] = "t-id"
            os.environ["THREADS_APP_SECRET"] = "t-sec"
            try:
                async def fake_post(self, url, data=None, json=None, headers=None, auth=None):
                    if "graph.threads.net/oauth/access_token" in url:
                        return _FakeResp(200, {"access_token": "th-short-1h", "expires_in": 3600})
                    return _FakeResp(404, {})

                async def fake_get(self, url, params=None, headers=None):
                    if "graph.threads.net/access_token" in url and (params or {}).get("grant_type") == "th_exchange_token":
                        return _FakeResp(200, {"access_token": "th-long-60d", "expires_in": 5184000})
                    if "graph.threads.net/v1.0/me" in url:
                        return _FakeResp(200, {"id": "1", "username": "sugu_threads"})
                    if "graph.facebook.com/v21.0/oauth/access_token" in url:
                        if (params or {}).get("grant_type") == "fb_exchange_token":
                            return _FakeResp(200, {"access_token": "fb-long-60d", "expires_in": 5184000})
                        return _FakeResp(200, {"access_token": "fb-short-1h", "expires_in": 3600})
                    if "graph.facebook.com/v21.0/me" in url:
                        return _FakeResp(200, {"id": "2", "name": "Sugu Meta"})
                    return _FakeResp(404, {})

                with patch.object(httpx.AsyncClient, "post", fake_post), patch.object(httpx.AsyncClient, "get", fake_get):
                    _PENDING["st-th"] = {"provider": "threads", "expires": str(time.time() + 600)}
                    acct_th = asyncio.run(exchange_authorization("threads", "code-1", "st-th"))
                    self.assertEqual(acct_th, "sugu_threads")
                    th_row = get_oauth_token_row("threads")
                    self.assertIsNotNone(th_row)
                    self.assertEqual(th_row["access_token"], "th-long-60d")
                    self.assertEqual(th_row["token_kind"], "long_lived_60d")

                    _PENDING["st-fb"] = {"provider": "meta", "expires": str(time.time() + 600)}
                    acct_fb = asyncio.run(exchange_authorization("meta", "code-2", "st-fb"))
                    self.assertEqual(acct_fb, "Sugu Meta")
                    fb_row = get_oauth_token_row("facebook")
                    ig_row = get_oauth_token_row("instagram")
                    self.assertEqual(fb_row["access_token"], "fb-long-60d")
                    self.assertEqual(fb_row["token_kind"], "long_lived_60d")
                    self.assertEqual(ig_row["access_token"], "fb-long-60d")
                    status = account_status()
                    self.assertTrue(status["threads"]["long_lived"])
                    self.assertTrue(status["facebook"]["long_lived"])
            finally:
                for k, v in [
                    ("SAMVAD_DB_PATH", prev_db),
                    ("META_APP_ID", prev_mid),
                    ("META_APP_SECRET", prev_msec),
                    ("THREADS_APP_ID", prev_tid),
                    ("THREADS_APP_SECRET", prev_tsec),
                ]:
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_connected_bluesky_and_mastodon_auto_pull_and_fallback(self) -> None:
        from app.schemas import FeedRequest, Platform, RawPost
        from app.services.oauth import upsert_oauth_token
        from app.services.pipeline import process_feed

        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "live_conn.db")
            try:
                upsert_oauth_token(
                    "bluesky",
                    access_token="bsky-jwt",
                    refresh_token="bsky-refresh",
                    expires_at=time.time() + 7200,
                    account="@sugu.bsky.social",
                    token_kind="auto_refresh_session",
                )
                upsert_oauth_token(
                    "mastodon",
                    access_token="masto-tok",
                    expires_at=0.0,
                    account="@sugu@mastodon.social",
                    instance="mastodon.social",
                    token_kind="non_expiring",
                )

                called_urls = []

                async def fake_get(self, url, params=None, headers=None):
                    called_urls.append(url)
                    if "app.bsky.feed.getTimeline" in url:
                        return _FakeResp(200, {"feed": []})
                    if "app.bsky.feed.getFeed" in url:
                        return _FakeResp(
                            200,
                            {
                                "feed": [
                                    {
                                        "post": {
                                            "uri": "at://did:plc:abc/app.bsky.feed.post/111",
                                            "author": {
                                                "displayName": "Alice Bluesky",
                                                "handle": "alice.bsky.social",
                                            },
                                            "record": {
                                                "text": "Open climate sensor network publishes 2026 benchmark dataset for urban air quality monitoring.",
                                                "createdAt": "2026-12-10T12:00:00Z",
                                                "langs": ["en"],
                                            },
                                            "likeCount": 42,
                                            "repostCount": 9,
                                            "replyCount": 4,
                                        }
                                    }
                                ]
                            },
                        )
                    if "/api/v1/timelines/home" in url:
                        return _FakeResp(200, [])
                    if "/api/v1/timelines/public" in url:
                        return _FakeResp(
                            200,
                            [
                                {
                                    "id": "masto-pub-1",
                                    "url": "https://mastodon.social/@bob/1",
                                    "content": "<p>PostgreSQL 18 vacuum improvements cut tail latency in half during concurrent writes.</p>",
                                    "created_at": "2026-12-10T12:05:00Z",
                                    "language": "en",
                                    "favourites_count": 31,
                                    "reblogs_count": 7,
                                    "replies_count": 3,
                                    "account": {
                                        "display_name": "Bob Mastodon",
                                        "acct": "bob@mastodon.social",
                                        "followers_count": 1200,
                                    },
                                }
                            ],
                        )
                    return _FakeResp(404, {})

                with patch.object(httpx.AsyncClient, "get", fake_get):
                    resp = asyncio.run(
                        process_feed(
                            FeedRequest(
                                include_demo=False,
                                include_live=False,
                                target_language="en",
                                min_fact_score=0,
                            )
                        )
                    )

                platforms = {p.platform.value for p in resp.original_posts}
                self.assertIn("bluesky", platforms)
                self.assertIn("mastodon", platforms)
                self.assertEqual(resp.connector_status["bluesky"]["count"], 1)
                self.assertEqual(resp.connector_status["mastodon"]["count"], 1)
                self.assertTrue(any("getTimeline" in u for u in called_urls))
                self.assertTrue(any("getFeed" in u for u in called_urls))
                self.assertTrue(any("timelines/home" in u for u in called_urls))
                self.assertTrue(any("timelines/public" in u for u in called_urls))

                # Recent live posts must rank above older demo posts so the stream flows visibly at the top
                from datetime import datetime, timezone
                recent_iso = datetime.now(timezone.utc).isoformat()
                with patch.object(httpx.AsyncClient, "get", fake_get):
                    resp_with_demo = asyncio.run(
                        process_feed(
                            FeedRequest(
                                include_demo=True,
                                include_live=False,
                                target_language="en",
                                min_fact_score=0,
                                custom_posts=[
                                    RawPost(
                                        id="live-now-1",
                                        platform=Platform.BLUESKY,
                                        author="Live Tester",
                                        text="Real-time ocean buoy telemetry snapshot streamed just now for Pacific buoys.",
                                        created_at=recent_iso,
                                    )
                                ],
                            )
                        )
                    )
                self.assertEqual(resp_with_demo.original_posts[0].id, "live-now-1")
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db

    def test_retires_viewed_demo_posts_sleeps_cross_post_fingerprints_and_stable_rss_ids(self) -> None:
        from datetime import datetime, timedelta, timezone
        from app.schemas import FeedRequest, Platform, RawPost
        from app.services.connectors import _parse_xml_feed_items
        from app.services.oauth import upsert_oauth_token
        from app.services.pipeline import process_feed
        from app.services.store import BASE_SLEEP_SECONDS, record_post_view, wake_post

        self.assertGreaterEqual(BASE_SLEEP_SECONDS, 86400)

        rss_v1 = """<rss><channel>
            <item><title>Sensor Grid</title><link>https://example.org/sensor</link><description>Grid update</description></item>
        </channel></rss>"""
        rss_v2 = """<rss><channel>
            <item><title>Other Item</title><link>https://example.org/other</link><description>Other</description></item>
            <item><title>Sensor Grid</title><link>https://example.org/sensor</link><description>Grid update</description></item>
        </channel></rss>"""
        id_a = _parse_xml_feed_items(rss_v1, platform=Platform.RSS, default_author="Wire")[0].id
        id_b = _parse_xml_feed_items(rss_v2, platform=Platform.RSS, default_author="Wire")[1].id
        self.assertEqual(id_a, id_b)

        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "repeat_fix.db")
            try:
                upsert_oauth_token(
                    "bluesky",
                    access_token="bsky-jwt",
                    refresh_token="bsky-refresh",
                    expires_at=time.time() + 7200,
                    account="@sugu.bsky.social",
                    token_kind="auto_refresh_session",
                )

                async def fake_get(self, url, params=None, headers=None):
                    if "app.bsky.feed.getTimeline" in url:
                        return _FakeResp(
                            200,
                            {
                                "feed": [
                                    {
                                        "post": {
                                            "uri": "at://did:plc:xyz/app.bsky.feed.post/999",
                                            "author": {"displayName": "Live Bsky", "handle": "live.bsky.social"},
                                            "record": {
                                                "text": "Fresh live climate buoy dataset released today from Arctic Station.",
                                                "createdAt": datetime.now(timezone.utc).isoformat(),
                                                "langs": ["en"],
                                            },
                                        }
                                    }
                                ]
                            },
                        )
                    return _FakeResp(404, {})

                with patch.object(httpx.AsyncClient, "get", fake_get):
                    # First pass indexes canonical fingerprints
                    initial = asyncio.run(
                        process_feed(FeedRequest(include_demo=True, include_live=False, min_fact_score=0))
                    )
                    self.assertIn("th-101", {p.id for p in initial.original_posts})

                    # Viewing th-101 (@evance_climate) sleeps it AND its canonical content across platforms
                    record_post_view("th-101", "sess-1", now=datetime.now(timezone.utc))
                    after_view = asyncio.run(
                        process_feed(
                            FeedRequest(
                                include_demo=True,
                                include_live=False,
                                platforms=[Platform.X, Platform.FACEBOOK, Platform.BLUESKY],
                                min_fact_score=0,
                            )
                        )
                    )
                    self.assertNotIn("x-102", {p.id for p in after_view.original_posts})
                    self.assertNotIn("fb-103", {p.id for p in after_view.original_posts})

                    # Even after th-101's old sleep expires, once live posts exist, viewed demo posts stay retired
                    wake_post("th-101")
                    live_resp = asyncio.run(
                        process_feed(FeedRequest(include_demo=True, include_live=False, min_fact_score=0))
                    )
                    live_ids = {p.id for p in live_resp.original_posts}
                    self.assertIn("bsky-999", live_ids)
                    self.assertNotIn("th-101", live_ids)
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db

    def test_hide_forever_and_unhide_endpoint_and_fingerprint_suppression(self) -> None:
        from fastapi.testclient import TestClient
        from app.main import app

        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "hide_forever.db")
            try:
                from app.services.ratelimit import clear_rate_limits
                clear_rate_limits()
                client = TestClient(app)
                reg = client.post(
                    "/api/auth/register",
                    json={"username": "hidetester", "password": "strongpassword123"},
                )
                self.assertEqual(reg.status_code, 200)
                # Initial process indexes demo cluster fingerprints
                r0 = client.post("/api/feed/process", json={"include_demo": True, "include_live": False})
                self.assertEqual(r0.status_code, 200)
                self.assertIn("th-101", {p["id"] for p in r0.json()["original_posts"]})

                # Hide forever removes th-101 AND cross-platform mirrors (x-102, fb-103) permanently
                h_resp = client.post("/api/posts/th-101/hide")
                self.assertEqual(h_resp.status_code, 200)
                self.assertTrue(h_resp.json()["hidden"])

                r1 = client.post(
                    "/api/feed/process",
                    json={"include_demo": True, "include_live": False, "platforms": ["threads", "x", "facebook"]},
                )
                self.assertEqual(r1.status_code, 200)
                ids1 = {p["id"] for p in r1.json()["original_posts"]}
                sleep1 = {p["id"] for p in r1.json()["sleeping_posts"]}
                self.assertNotIn("th-101", ids1)
                self.assertNotIn("x-102", ids1)
                self.assertNotIn("fb-103", ids1)
                self.assertNotIn("th-101", sleep1)

                # Undo unhides it cleanly
                u_resp = client.delete("/api/posts/th-101/hide")
                self.assertEqual(u_resp.status_code, 200)
                self.assertTrue(u_resp.json()["unhidden"])

                r2 = client.post("/api/feed/process", json={"include_demo": True, "include_live": False})
                self.assertIn("th-101", {p["id"] for p in r2.json()["original_posts"]})
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db

    def test_orphan_comments_attach_to_parent_posts_on_bluesky_and_mastodon(self) -> None:
        from app.schemas import FeedRequest, Platform
        from app.services.pipeline import process_feed

        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "threads_test.db")
            try:
                async def fake_get(self, url, params=None, headers=None):
                    if "app.bsky.feed.getFeed" in url:
                        return _FakeResp(
                            200,
                            {
                                "feed": [
                                    # Reply whose parent is already embedded in reply.parent
                                    {
                                        "post": {
                                            "uri": "at://did:plc:r1/app.bsky.feed.post/reply1",
                                            "author": {"displayName": "Commenter", "handle": "commenter.bsky.social"},
                                            "record": {
                                                "text": "Nuevo informe confirmado con medidas locales de este trimestre.",
                                                "createdAt": "2026-12-12T10:05:00Z",
                                                "reply": {
                                                    "parent": {"uri": "at://did:plc:p1/app.bsky.feed.post/parent1"},
                                                    "root": {"uri": "at://did:plc:p1/app.bsky.feed.post/parent1"},
                                                },
                                            },
                                            "likeCount": 12,
                                        },
                                        "reply": {
                                            "parent": {
                                                "uri": "at://did:plc:p1/app.bsky.feed.post/parent1",
                                                "author": {"displayName": "Parent Author", "handle": "parent.bsky.social"},
                                                "record": {
                                                    "text": "Grid battery storage doubled across Texas wind corridors in 2026.",
                                                    "createdAt": "2026-12-12T09:50:00Z",
                                                },
                                                "likeCount": 88,
                                            }
                                        },
                                    },
                                ]
                            },
                        )
                    if "app.bsky.feed.searchPosts" in url:
                        return _FakeResp(
                            200,
                            {
                                "posts": [
                                    # Reply whose parent wasn't embedded -> hydrated via getPosts
                                    {
                                        "uri": "at://did:plc:r2/app.bsky.feed.post/reply2",
                                        "author": {"displayName": "Responder 2", "handle": "resp2.bsky.social"},
                                        "record": {
                                            "text": "Confirmed in the ERCOT telemetry snapshot as well.",
                                            "createdAt": "2026-12-12T10:06:00Z",
                                            "reply": {
                                                "parent": {"uri": "at://did:plc:p1/app.bsky.feed.post/parent1"},
                                                "root": {"uri": "at://did:plc:p1/app.bsky.feed.post/parent1"},
                                            },
                                        },
                                    },
                                    # Orphan whose parent 404s -> must be dropped, never shown alone
                                    {
                                        "uri": "at://did:plc:orphan/app.bsky.feed.post/deadreply",
                                        "author": {"displayName": "Orphan", "handle": "orphan.bsky.social"},
                                        "record": {
                                            "text": "Yes totally agree!",
                                            "reply": {
                                                "parent": {"uri": "at://did:plc:missing/app.bsky.feed.post/404"},
                                                "root": {"uri": "at://did:plc:missing/app.bsky.feed.post/404"},
                                            },
                                        },
                                    },
                                ]
                            },
                        )
                    if "timelines/tag/" in url:
                        return _FakeResp(
                            200,
                            [
                                {
                                    "id": "masto-reply-1",
                                    "url": "https://mastodon.social/@mreply/1",
                                    "in_reply_to_id": "masto-root-1",
                                    "content": "<p>Great breakdown, the latency graph makes the bottleneck obvious.</p>",
                                    "created_at": "2026-12-12T10:10:00Z",
                                    "account": {"display_name": "Masto Commenter", "acct": "mreply@mastodon.social"},
                                },
                                {
                                    "id": "masto-orphan-404",
                                    "url": "https://mastodon.social/@orphan/2",
                                    "in_reply_to_id": "masto-missing-404",
                                    "content": "<p>Wait what about step 3?</p>",
                                    "created_at": "2026-12-12T10:11:00Z",
                                    "account": {"display_name": "Lost", "acct": "lost@mastodon.social"},
                                },
                            ],
                        )
                    if "/api/v1/statuses/masto-root-1" in url:
                        return _FakeResp(
                            200,
                            {
                                "id": "masto-root-1",
                                "url": "https://mastodon.social/@mroot/1",
                                "in_reply_to_id": None,
                                "content": "<p>Published open benchmarks for async Postgres connection pooling under burst load.</p>",
                                "created_at": "2026-12-12T09:55:00Z",
                                "account": {"display_name": "Masto Root", "acct": "mroot@mastodon.social", "followers_count": 3200},
                            },
                        )
                    return _FakeResp(404, {})

                with patch.object(httpx.AsyncClient, "get", fake_get):
                    resp = asyncio.run(
                        process_feed(
                            FeedRequest(
                                include_demo=False,
                                include_live=True,
                                platforms=[Platform.BLUESKY, Platform.MASTODON],
                                target_language="en",
                                min_fact_score=0,
                            )
                        )
                    )

                by_id = {p.id: p for p in resp.original_posts}
                # Neither orphan reply appears as a standalone post
                self.assertNotIn("bsky-deadreply", by_id)
                self.assertNotIn("masto-orphan-404", by_id)
                self.assertNotIn("bsky-reply1", by_id)
                self.assertNotIn("masto-reply-1", by_id)

                # Parent posts appear WITH their comments attached
                self.assertIn("bsky-parent1", by_id)
                bsky_comment_ids = {c.id for c in by_id["bsky-parent1"].comments}
                self.assertEqual(bsky_comment_ids, {"bsky-reply1", "bsky-reply2"})
                self.assertTrue(any(c.translated_text for c in by_id["bsky-parent1"].comments))

                self.assertIn("masto-masto-root-1", by_id)
                self.assertEqual([c.id for c in by_id["masto-masto-root-1"].comments], ["masto-masto-reply-1"])
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db

    def test_quote_retweets_and_reposts_show_original_post_with_comment(self) -> None:
        from app.schemas import FeedRequest, Platform
        from app.services.pipeline import process_feed

        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            prev_x = os.environ.get("X_BEARER_TOKEN")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "quote_test.db")
            os.environ["X_BEARER_TOKEN"] = "x-tok-test"
            try:
                async def fake_get(self, url, params=None, headers=None):
                    if "app.bsky.feed.getFeed" in url:
                        return _FakeResp(
                            200,
                            {
                                "feed": [
                                    # Repost of a quote-post with recordWithMedia embed
                                    {
                                        "post": {
                                            "uri": "at://did:plc:q1/app.bsky.feed.post/quoter1",
                                            "author": {"displayName": "Quoter", "handle": "quoter.bsky.social"},
                                            "record": {"text": "Must read thread on grid inverters!", "createdAt": "2026-12-14T10:05:00Z"},
                                            "embed": {
                                                "$type": "app.bsky.embed.recordWithMedia#view",
                                                "record": {
                                                    "record": {
                                                        "uri": "at://did:plc:orig/app.bsky.feed.post/origpost1",
                                                        "author": {"displayName": "Energy Lab", "handle": "energylab.bsky.social"},
                                                        "value": {
                                                            "text": "2026 grid-forming inverter field trials achieved 99.4% stability across 14 substations.",
                                                            "createdAt": "2026-12-14T09:00:00Z",
                                                        },
                                                        "likeCount": 420,
                                                    }
                                                },
                                            },
                                        },
                                        "reason": {"$type": "app.bsky.feed.defs#reasonRepost"},
                                    }
                                ]
                            },
                        )
                    if "timelines/tag/" in url:
                        return _FakeResp(
                            200,
                            [
                                {
                                    "id": "masto-quoter-1",
                                    "url": "https://mastodon.social/@mquoter/1",
                                    "in_reply_to_id": None,
                                    "content": "<p>Solid peer-reviewed replication.</p>",
                                    "created_at": "2026-12-14T10:10:00Z",
                                    "account": {"display_name": "Masto Quoter", "acct": "mquoter@mastodon.social"},
                                    "quote": {
                                        "quoted_status": {
                                            "id": "masto-orig-77",
                                            "url": "https://mastodon.social/@cern/77",
                                            "content": "<p>CERN open dataset confirms beam luminosity calibration milestone.</p>",
                                            "created_at": "2026-12-14T08:30:00Z",
                                            "account": {"display_name": "CERN Lab", "acct": "cern@mastodon.social", "followers_count": 90000},
                                        }
                                    },
                                }
                            ],
                        )
                    if url.endswith("/2/users/me"):
                        return _FakeResp(200, {"data": {"id": "me1", "name": "Reader", "username": "reader"}})
                    if "timelines/reverse_chronological" in url or "twitter.com/2/tweets/search/recent" in url:
                        return _FakeResp(
                            200,
                            {
                                "data": [
                                    {
                                        "id": "qt-2",
                                        "author_id": "u_qt",
                                        "text": "Important takeaway for Postgres operators https://t.co/qt",
                                        "referenced_tweets": [{"type": "quoted", "id": "orig-x-55"}],
                                    }
                                ],
                                "includes": {
                                    "users": [
                                        {"id": "u_qt", "name": "X Quoter", "username": "xquoter"},
                                        {"id": "u_orig", "name": "PG Core", "username": "pgcore", "verified": True},
                                    ],
                                    "tweets": [
                                        {
                                            "id": "orig-x-55",
                                            "author_id": "u_orig",
                                            "text": "PostgreSQL 18 async I/O subsystem reduces sequential read stalls by 44% https://t.co/pg",
                                            "created_at": "2026-12-14T08:00:00Z",
                                            "entities": {"urls": [{"expanded_url": "https://postgresql.org/docs/18"}]},
                                        }
                                    ],
                                },
                            },
                        )
                    return _FakeResp(404, {})

                with patch.object(httpx.AsyncClient, "get", fake_get):
                    resp = asyncio.run(
                        process_feed(
                            FeedRequest(
                                include_demo=False,
                                include_live=True,
                                platforms=[Platform.BLUESKY, Platform.MASTODON, Platform.X],
                                target_language="en",
                                min_fact_score=0,
                            )
                        )
                    )

                by_id = {p.id: p for p in resp.original_posts}
                self.assertIn("bsky-origpost1", by_id)
                self.assertNotIn("bsky-quoter1", by_id)
                self.assertEqual(by_id["bsky-origpost1"].author, "Energy Lab")
                self.assertEqual([c.id for c in by_id["bsky-origpost1"].comments], ["bsky-quoter1"])

                self.assertIn("masto-masto-orig-77", by_id)
                self.assertNotIn("masto-masto-quoter-1", by_id)
                self.assertEqual(by_id["masto-masto-orig-77"].author, "CERN Lab")
                self.assertEqual([c.id for c in by_id["masto-masto-orig-77"].comments], ["masto-masto-quoter-1"])

                self.assertIn("x-oauth-orig-x-55", by_id)
                self.assertNotIn("x-oauth-qt-2", by_id)
                self.assertEqual(by_id["x-oauth-orig-x-55"].author, "PG Core")
                self.assertEqual([c.id for c in by_id["x-oauth-orig-x-55"].comments], ["x-oauth-qt-2"])
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db
                if prev_x is None:
                    os.environ.pop("X_BEARER_TOKEN", None)
                else:
                    os.environ["X_BEARER_TOKEN"] = prev_x

    def test_x_note_tweet_video_poster_and_synced_enrichment(self) -> None:
        from app.schemas import FeedRequest, Platform, RawPost
        from app.services.pipeline import normalize_media, process_feed
        from app.services.store import ingest_synced_posts, list_user_posts

        prev_x = os.environ.get("X_BEARER_TOKEN")
        prev_db = os.environ.get("SAMVAD_DB_PATH")
        with tempfile.TemporaryDirectory() as tmpdir:
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "x_enrich.db")
            os.environ["X_BEARER_TOKEN"] = "bearer-note-test"
            try:
                long_note = (
                    "Full long-form X Note Tweet explaining the exact architecture behind our new inference cluster "
                    "and benchmark methodology in detail so readers get complete context. https://t.co/doc123"
                )

                seen_params = []

                async def fake_x_get(client_self, url, params=None, headers=None):
                    seen_params.append(params or {})
                    return _FakeResp(
                        200,
                        {
                            "data": [
                                {
                                    "id": "555001",
                                    "text": "Full long-form X Note Tweet explaining...",
                                    "note_tweet": {
                                        "text": long_note,
                                        "entities": {
                                            "urls": [
                                                {
                                                    "url": "https://t.co/doc123",
                                                    "expanded_url": "https://example.org/inference-report",
                                                    "title": "Inference Cluster Benchmark 2026",
                                                    "description": "Measured throughput and latency across 8 nodes.",
                                                    "images": [{"url": "https://example.org/card.png"}],
                                                }
                                            ]
                                        },
                                    },
                                    "author_id": "u1",
                                    "attachments": {"media_keys": ["m_vid"]},
                                    "public_metrics": {"like_count": 88, "impression_count": 4200},
                                }
                            ],
                            "includes": {
                                "users": [{"id": "u1", "name": "Cluster Lab", "username": "clusterlab", "verified": True}],
                                "media": [
                                    {
                                        "media_key": "m_vid",
                                        "type": "video",
                                        "preview_image_url": "https://pbs.twimg.com/amplify_video_thumb/555/img.jpg",
                                    }
                                ],
                            },
                        },
                    )

                with patch.object(httpx.AsyncClient, "get", fake_x_get):
                    x_posts, x_st = asyncio.run(fetch_x_posts_with_status(query="inference"))

                self.assertEqual(x_st["status"], "ok")
                self.assertIn("note_tweet", seen_params[0].get("tweet.fields", ""))
                self.assertEqual(len(x_posts), 1)
                self.assertIn("complete context", x_posts[0].text)
                self.assertIn("https://example.org/inference-report", x_posts[0].text)
                _, norm_media = normalize_media(x_posts[0])
                types = [m["type"] for m in norm_media]
                self.assertIn("video_poster", types)
                self.assertIn("link", types)
                link_item = next(m for m in norm_media if m["type"] == "link")
                self.assertEqual(link_item["title"], "Inference Cluster Benchmark 2026")
                self.assertEqual(link_item["domain"], "example.org")

                # Synced X post: initial truncated sync with /analytics URL gets upgraded on richer re-sync
                n1 = ingest_synced_posts(
                    [
                        RawPost(
                            id="x-ext-999111",
                            platform=Platform.X,
                            author="Alice",
                            author_handle="@alice",
                            text="Short truncated preview from timeline...",
                            url="https://x.com/alice/status/999111/analytics",
                        )
                    ]
                )
                self.assertEqual(n1, 1)

                n2 = ingest_synced_posts(
                    [
                        RawPost(
                            id="x-ext-999111",
                            platform=Platform.X,
                            author="Alice",
                            author_handle="@alice",
                            text="Short truncated preview from timeline expanded into the full complete explanation with all supporting facts and context.",
                            quoted_text="Bob (@bob): Original benchmark data published today with reproducible scripts.",
                            url="https://x.com/alice/status/999111",
                            media_type="video_poster",
                            metadata={
                                "media": [
                                    {
                                        "type": "video_poster",
                                        "url": "https://x.com/alice/status/999111",
                                        "thumbnail": "https://pbs.twimg.com/amplify_video_thumb/999/thumb.jpg",
                                        "alt": "Watch video on X",
                                    }
                                ]
                            },
                            views=15400,
                        )
                    ]
                )
                self.assertEqual(n2, 1)

                stored = list_user_posts()
                self.assertEqual(len(stored), 1)
                self.assertEqual(stored[0].url, "https://x.com/alice/status/999111")
                self.assertIn("full complete explanation", stored[0].text)
                self.assertIn("Bob (@bob):", stored[0].quoted_text or "")
                self.assertEqual(stored[0].views, 15400)

                feed_resp = asyncio.run(
                    process_feed(
                        FeedRequest(
                            include_demo=False,
                            include_live=False,
                            platforms=[Platform.X],
                            min_fact_score=0,
                        )
                    )
                )
                self.assertEqual(len(feed_resp.original_posts), 1)
                self.assertIn("Bob (@bob):", feed_resp.original_posts[0].quoted_text or "")
                self.assertEqual(feed_resp.original_posts[0].media[0]["type"], "video_poster")
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db
                if prev_x is None:
                    os.environ.pop("X_BEARER_TOKEN", None)
                else:
                    os.environ["X_BEARER_TOKEN"] = prev_x

    def test_global_content_sites_cover_at_least_15_and_fetch_concurrently(self) -> None:
        sites = get_global_content_sites()
        self.assertGreaterEqual(len(sites), 20)
        names = {s["name"] for s in sites}
        urls = {s["url"] for s in sites}
        self.assertEqual(len(names), len(sites))
        self.assertEqual(len(urls), len(sites))
        self.assertIn("BBC World", names)
        self.assertIn("TechCrunch", names)
        self.assertIn("The Economist", names)
        self.assertIn("NASA", names)

        requested_urls: list[str] = []

        async def fake_get(self, url, params=None, headers=None):
            requested_urls.append(url)
            slug = hashlib_slug(url)
            xml = f"""<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
              <channel>
                <item>
                  <title>Global Dispatch {slug}</title>
                  <link>https://example.org/story/{slug}</link>
                  <description>Detailed original reporting from {slug}.</description>
                  <media:content url="https://cdn.example.org/{slug}.jpg" medium="image" />
                </item>
              </channel>
            </rss>"""
            return _FakeResp(200, text=xml)

        def hashlib_slug(val: str) -> str:
            import hashlib
            return hashlib.sha1(val.encode("utf-8")).hexdigest()[:8]

        _RSS_SITE_CACHE.clear()
        try:
            with patch.object(httpx.AsyncClient, "get", fake_get):
                posts, status = asyncio.run(fetch_rss_posts_with_status(limit=1))
                self.assertEqual(status["status"], "ok")
                self.assertEqual(status["site_count"], len(sites))
                self.assertEqual(len(requested_urls), len(sites))
                self.assertEqual(len(posts), len(sites))
                self.assertEqual(posts[0].media_type, "image")
                self.assertTrue(posts[0].metadata.get("media"))

                # Immediate second pull hits the TTL cache for zero redundant HTTP calls
                requested_urls.clear()
                posts_cached, cached_status = asyncio.run(fetch_rss_posts_with_status(limit=1))
                self.assertEqual(requested_urls, [])
                self.assertEqual(cached_status["site_count"], len(sites))
                self.assertEqual(len(posts_cached), len(sites))

                # Explicit rss_feeds subset bypasses full catalog and respects chosen sites
                subset_urls = [sites[0]["url"], sites[1]["url"]]
                subset_posts, subset_status = asyncio.run(fetch_rss_posts_with_status(feed_urls=subset_urls, limit=1))
                self.assertEqual(requested_urls, subset_urls)
                self.assertEqual(subset_status["site_count"], 2)
                self.assertEqual(len(subset_posts), 2)
        finally:
            _RSS_SITE_CACHE.clear()

    def test_connectors_status_exposes_global_sites_and_pipeline_filters_rss_feeds(self) -> None:
        client = TestClient(app)
        resp = client.get("/api/connectors/status")
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertIn("global_sites", payload)
        self.assertGreaterEqual(len(payload["global_sites"]), 20)
        self.assertEqual(payload["rss"]["site_count"], len(payload["global_sites"]))
        for entry in payload["global_sites"]:
            self.assertIn("url", entry)
            self.assertIn("name", entry)
            self.assertIn("topic", entry)

        from app.schemas import FeedRequest  # noqa: E402
        from app.services.pipeline import process_feed  # noqa: E402

        seen_urls: list[str] = []

        async def fake_rss_only(self, url, params=None, headers=None):
            seen_urls.append(url)
            xml = """<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0"><channel><item>
              <title>NASA Artemis telemetry update published today</title>
              <link>https://www.nasa.gov/artemis-test</link>
              <description>Clean direct agency engineering report without spam.</description>
            </item></channel></rss>"""
            return _FakeResp(200, text=xml)

        target_url = "https://www.nasa.gov/rss/dyn/breaking_news.rss"
        with patch.object(httpx.AsyncClient, "get", fake_rss_only):
            feed_resp = asyncio.run(
                process_feed(
                    FeedRequest(
                        include_demo=False,
                        include_live=True,
                        platforms=[Platform.RSS],
                        rss_feeds=[target_url],
                        min_fact_score=0,
                    )
                )
            )
        self.assertEqual(seen_urls, [target_url])
        self.assertEqual(len(feed_resp.original_posts), 1)
        self.assertEqual(feed_resp.original_posts[0].author, "NASA")

    def test_podcast_audio_enclosure_and_resolve_youtube_substack_ssrf(self) -> None:
        podcast_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><item>
          <title>Episode 42: Distributed Systems</title>
          <link>https://example.org/pod/42</link>
          <description>Deep dive into replication protocols.</description>
          <enclosure url="https://cdn.example.org/ep42.mp3" type="audio/mpeg" />
        </item></channel></rss>"""
        items = _parse_xml_feed_items(podcast_xml, platform=Platform.RSS, default_author="Tech Podcast", limit=2)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].media_type, "audio")
        self.assertEqual(items[0].metadata["media"][0]["type"], "audio")
        self.assertEqual(items[0].metadata["media"][0]["url"], "https://cdn.example.org/ep42.mp3")

        client = TestClient(app)

        # Substack shorthand resolution
        sub_res = client.post("/api/connectors/resolve", json={"input": "simonwillison", "kind": "substack"})
        self.assertEqual(sub_res.status_code, 200)
        self.assertEqual(sub_res.json()["feed_url"], "https://simonwillison.substack.com/feed")
        self.assertEqual(sub_res.json()["kind"], "substack")

        # Direct YouTube channel ID resolution
        yt_res = client.post(
            "/api/connectors/resolve",
            json={"input": "https://www.youtube.com/channel/UC_x5XG1OV2P6uZZ5FSM9Ttw", "kind": "youtube"},
        )
        self.assertEqual(yt_res.status_code, 200)
        self.assertEqual(
            yt_res.json()["feed_url"],
            "https://www.youtube.com/feeds/videos.xml?channel_id=UC_x5XG1OV2P6uZZ5FSM9Ttw",
        )

        # SSRF protection on proxy fetch
        bad_fetch = client.post("/api/connectors/fetch", json={"url": "http://127.0.0.1/secret.xml"})
        self.assertEqual(bad_fetch.status_code, 400)

        # HTML auto-discovery for niche blogs/sites
        class _DiscoveryResp:
            def __init__(self, ctype: str, text: str) -> None:
                self.status_code = 200
                self.headers = {"content-type": ctype}
                self.text = text

        html_page = """<html><head>
          <title>Indie Engineering Blog</title>
          <link rel="alternate" type="application/rss+xml" title="Indie Feed" href="/rss.xml" />
        </head><body></body></html>"""

        async def fake_site_get(self, url, **kwargs):
            return _DiscoveryResp("text/html; charset=utf-8", html_page)

        with (
            patch("app.services.reader.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]),
            patch.object(httpx.AsyncClient, "get", fake_site_get),
        ):
            niche_res = client.post("/api/connectors/resolve", json={"input": "https://example.org/", "kind": "auto"})
            self.assertEqual(niche_res.status_code, 200)
            self.assertEqual(niche_res.json()["feed_url"], "https://example.org/rss.xml")
            self.assertEqual(niche_res.json()["title"], "Indie Feed")

            proxy_res = client.post("/api/connectors/fetch", json={"url": "https://example.org/rss.xml"})
            self.assertEqual(proxy_res.status_code, 200)
            self.assertIn("Indie Feed", proxy_res.json()["body"])

        status_data = client.get("/api/connectors/status").json()
        for key in ("reddit", "youtube", "substack", "podcast", "tiktok"):
            self.assertIn(key, status_data)
            self.assertTrue(status_data[key]["ready"])

        # Verify synced TikTok post ingestion & pipeline processing
        from app.schemas import FeedRequest, RawPost  # noqa: E402
        from app.services.pipeline import process_feed  # noqa: E402
        from app.services.store import ingest_synced_posts  # noqa: E402

        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "tt_samvad.db")
            try:
                count = ingest_synced_posts([
                    RawPost(
                        id="tiktok-ext-745123",
                        platform=Platform.TIKTOK,
                        author="science_lab",
                        author_handle="@science_lab",
                        text="How superconductor levitation works in slow motion using liquid nitrogen.",
                        url="https://www.tiktok.com/@science_lab/video/745123",
                        likes=4200,
                        replies=140,
                        media_type="video_poster",
                        metadata={"media": [{"type": "video_poster", "url": "https://www.tiktok.com/@science_lab/video/745123"}]},
                    )
                ])
                self.assertEqual(count, 1)
                feed_out = asyncio.run(
                    process_feed(FeedRequest(include_demo=False, include_live=False, platforms=[Platform.TIKTOK], min_fact_score=0))
                )
                self.assertEqual(len(feed_out.original_posts), 1)
                self.assertEqual(feed_out.original_posts[0].platform, Platform.TIKTOK)
            finally:
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db

    def test_x_user_and_feed_caching_plus_429_cooldown(self) -> None:
        from app.services.connectors import _clear_x_cache

        prev_x = os.environ.get("X_BEARER_TOKEN")
        _clear_x_cache()
        try:
            os.environ["X_BEARER_TOKEN"] = "bearer-cache-429-test"
            calls = []

            async def fake_x_get(client_self, url, params=None, headers=None):
                calls.append(url)
                if "/2/users/me" in url:
                    return _FakeResp(200, {"data": {"id": "u42", "name": "Cached User", "username": "cached_user"}})
                return _FakeResp(200, {
                    "data": [{
                        "id": "8801",
                        "text": "Fresh telemetry stream benchmark published for 2026 systems.",
                        "author_id": "u42",
                        "public_metrics": {"like_count": 12, "retweet_count": 2, "reply_count": 1, "impression_count": 300},
                    }],
                    "includes": {"users": [{"id": "u42", "name": "Cached User", "username": "cached_user", "verified": True}]},
                })

            with patch.object(httpx.AsyncClient, "get", fake_x_get):
                posts1, st1 = asyncio.run(fetch_x_posts_with_status(query=""))
                self.assertEqual(st1["status"], "ok")
                self.assertEqual(len(posts1), 1)
                # Immediate second pull must serve from feed cache with zero HTTP calls
                posts2, st2 = asyncio.run(fetch_x_posts_with_status(query=""))
                self.assertEqual(st2["detail"], "cached")
                self.assertEqual(len(calls), 2)

            # A 429 on /users/me triggers cooldown and avoids hammering X on subsequent polls
            _clear_x_cache()
            os.environ["X_BEARER_TOKEN"] = "bearer-429-cooldown"
            calls_429 = []

            async def fake_x_429(client_self, url, params=None, headers=None):
                calls_429.append(url)
                return _FakeResp(429, {"title": "Too Many Requests"})

            with patch.object(httpx.AsyncClient, "get", fake_x_429):
                p_err1, s_err1 = asyncio.run(fetch_x_posts_with_status(query=""))
                self.assertEqual(s_err1["status"], "error")
                self.assertIn("429", s_err1["detail"])
                self.assertEqual(len(calls_429), 1)
                p_err2, s_err2 = asyncio.run(fetch_x_posts_with_status(query=""))
                self.assertEqual(s_err2["status"], "error")
                self.assertIn("429", s_err2["detail"])
                self.assertEqual(len(calls_429), 1)
        finally:
            _clear_x_cache()
            if prev_x is None:
                os.environ.pop("X_BEARER_TOKEN", None)
            else:
                os.environ["X_BEARER_TOKEN"] = prev_x


if __name__ == "__main__":
    unittest.main()
