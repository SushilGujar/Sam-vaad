from __future__ import annotations

import asyncio
import math
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.main import app  # noqa: E402
from app.schemas import FeedRequest, Platform, RawPost, Strictness  # noqa: E402
from app.services.dedup import canonicalize_text, canonicalize_url, deduplicate_posts  # noqa: E402
from app.services.fact_scorer import score_factuality_deterministic  # noqa: E402
from app.services.noise_filter import evaluate_noise  # noqa: E402
from app.services.pipeline import process_feed  # noqa: E402
from app.services.store import BASE_SLEEP_SECONDS, compute_sleep_duration_seconds, record_post_view  # noqa: E402
from app.services.translator import (  # noqa: E402
    _LLM_COOLDOWN_UNTIL,
    _TRANSLATION_CACHE,
    _mymemory_translate,
    detect_language,
    translate_text,
)


class TestVerityFeedPipeline(unittest.TestCase):
    def test_canonicalize_url_strips_tracking(self) -> None:
        raw = "https://www.Europa.eu/energy/report/?utm_source=x&fbclid=IwAR99&keep=1#top"
        self.assertEqual(canonicalize_url(raw), "https://europa.eu/energy/report?keep=1")
        self.assertEqual(
            canonicalize_text("Expanded AI post.\xa0\n1\n/\n2"),
            "Expanded AI post. 1/2",
        )

    def test_dedup_keeps_earliest_original_and_suppresses_reposts(self) -> None:
        posts = [
            RawPost(
                id="repost-1",
                platform=Platform.X,
                author="Aggregator",
                author_handle="@agg",
                text="RT @orig: Solar output reached 28.4% of demand in Q2 2026 https://europa.eu/solar?utm_source=x",
                created_at="2026-12-04T10:00:00Z",
                is_repost=True,
            ),
            RawPost(
                id="orig-1",
                platform=Platform.THREADS,
                author="Dr. Vance",
                author_handle="@orig",
                text="Solar output reached 28.4% of demand in Q2 2026 https://europa.eu/solar",
                created_at="2026-12-04T09:00:00Z",
                is_repost=False,
            ),
            RawPost(
                id="dup-2",
                platform=Platform.FACEBOOK,
                author="Mirror",
                text="Solar output reached 28.4% of demand in Q2 2026 https://europa.eu/solar?fbclid=abc",
                created_at="2026-12-04T11:00:00Z",
            ),
        ]
        clusters, suppressed = deduplicate_posts(posts)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0].canonical_post.id, "orig-1")
        self.assertEqual(clusters[0].duplicate_count, 2)
        self.assertEqual(len(suppressed), 2)

    def test_noise_filter_catches_engagement_bait_and_spam(self) -> None:
        spam = RawPost(
            id="s1",
            platform=Platform.X,
            author="Spammer",
            text="AIRDROP LIVE! Claim your $NOVA 100x gem! Like & RT and comment 'WIN' below!! #crypto #web3 #gem #airdrop #promo",
        )
        res = evaluate_noise(spam, spam.text, Strictness.BALANCED)
        self.assertTrue(res.is_noise)
        self.assertIn("promo_spam", res.flags)
        self.assertIn("engagement_bait", res.flags)

        signal = RawPost(
            id="g1",
            platform=Platform.BLUESKY,
            author="Lab",
            author_verified=True,
            text="According to published CERN measurements, proton beam luminosity increased by 14.2% in run 3. https://home.cern/news",
            external_urls=["https://home.cern/news"],
        )
        res_good = evaluate_noise(signal, signal.text, Strictness.BALANCED)
        self.assertFalse(res_good.is_noise)
        self.assertGreaterEqual(res_good.signal_score, 80)

        short_vid = RawPost(
            id="v1",
            platform=Platform.MASTODON,
            author="ClipLab",
            text="Rocket burn",
            media_type="video",
            metadata={"media": [{"type": "video", "url": "https://cdn.example.org/burn.mp4"}]},
        )
        res_vid = evaluate_noise(short_vid, short_vid.text, Strictness.BALANCED)
        self.assertFalse(res_vid.is_noise)

    def test_asset_cache_headers_and_persistent_llm_caches(self) -> None:
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services.fact_scorer import _FACT_LLM_CACHE, refine_fact_score_with_llm
        from app.services.translator import _TRANSLATION_CACHE, translate_text

        client = TestClient(app)
        root_resp = client.get("/")
        self.assertEqual(root_resp.status_code, 200)
        self.assertEqual(root_resp.headers.get("cache-control"), "no-store")

        ver_asset = client.get("/assets/styles.css?v=68")
        self.assertEqual(ver_asset.status_code, 200)
        self.assertIn("immutable", ver_asset.headers.get("cache-control", ""))

        with tempfile.TemporaryDirectory() as tmpdir:
            prev_db = os.environ.get("SAMVAD_DB_PATH")
            prev_xai = os.environ.get("XAI_API_KEY")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "cache_test.db")
            _FACT_LLM_CACHE.clear()
            _TRANSLATION_CACHE.clear()
            try:
                from app.services.store import save_cached_fact_refinement, save_cached_translation
                from app.services.translator import _persistent_cache_key

                # Translation persistent SQLite cache hits even after in-memory cache clear
                sample_es = "Nuevo informe científico sobre energía solar publicado hoy."
                save_cached_translation(_persistent_cache_key("es", sample_es, "en"), "New scientific report on solar energy published today.", "grok-3-mini")
                tr_out, src_lang, changed, engine = asyncio.run(translate_text(sample_es, target_language="en", source_language="es"))
                self.assertEqual(tr_out, "New scientific report on solar energy published today.")
                self.assertEqual(engine, "grok-3-mini")
                self.assertTrue(changed)

                # Fact-scorer persistent SQLite cache prevents repeat LLM calls when key is configured
                os.environ["XAI_API_KEY"] = "test-xai-cache-key"
                import hashlib
                ptag = f"grok:{os.getenv('GROK_MODEL', 'grok-3-mini')}:{hashlib.sha1(b'test-xai-cache-key').hexdigest()[:8]}"
                fact_text = "CERN publishes 2026 luminosity measurements."
                pkey = hashlib.sha256(f"{ptag}|{fact_text[:1500]}".encode("utf-8")).hexdigest()
                save_cached_fact_refinement(pkey, 82, "Cached verdict.", ["Luminosity measured"], "grok-3-mini-ungrounded", False, [])
                refined = asyncio.run(refine_fact_score_with_llm(fact_text, 75, []))
                self.assertIsNotNone(refined)
                self.assertEqual(refined[0], 82)
                self.assertEqual(refined[3], "grok-3-mini-ungrounded")
            finally:
                _FACT_LLM_CACHE.clear()
                _TRANSLATION_CACHE.clear()
                if prev_xai is None:
                    os.environ.pop("XAI_API_KEY", None)
                else:
                    os.environ["XAI_API_KEY"] = prev_xai
                if prev_db is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev_db

    def test_fact_scorer_rewards_primary_citations_and_penalizes_rumors(self) -> None:
        cited = RawPost(
            id="c1",
            platform=Platform.MASTODON,
            author="ESA",
            author_verified=True,
            author_followers=80_000,
            text="According to calibrated telemetry published in 2026, Euclid mapped 14 million galaxies (18.5% wider field). https://www.esa.int/euclid",
            external_urls=["https://www.esa.int/euclid"],
        )
        rumor = RawPost(
            id="r1",
            platform=Platform.FACEBOOK,
            author="Anon",
            text="100% PROVEN! Secretly confirmed memo says 60% failure rate and they don't want you to know! Share before deleted!!",
        )
        s_cited, tier_cited, _, _, _ = score_factuality_deterministic(cited, cited.text, cited.external_urls, 1)
        s_rumor, tier_rumor, _, _, _ = score_factuality_deterministic(rumor, rumor.text, [], 0)
        self.assertGreaterEqual(s_cited, 75)
        self.assertLess(s_rumor, 45)
        self.assertIn(tier_cited, ("Well-Cited", "Cited"))
        self.assertIn(tier_rumor, ("Unverified", "Unverified · Caution"))

    def test_language_detection_and_native_translation(self) -> None:
        self.assertEqual(detect_language("国立情報学研究所の最新研究によると、削減されました"), "ja")
        self.assertEqual(detect_language("Nuevo informe del Observatorio Europeo del Clima"), "es")

        translated, src, is_tr, engine = asyncio.run(
            translate_text(
                "Nuevo informe del Observatorio Europeo del Clima: la generación solar superó el 28.4%",
                target_language="en",
            )
        )
        self.assertEqual(src, "es")
        self.assertTrue(is_tr)
        self.assertIn(
            engine,
            {"local-lexicon-engine", "google-web-translate", "mymemory-web-translate", "gemini-2.5-flash", "gpt-4o-mini", "grok-2", "grok-3-mini", "google-translate-v2"},
        )
        self.assertIn("New report from the European Climate Observatory", translated)

    def test_end_to_end_pipeline_and_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "e2e_samvad.db")
            try:
                res = asyncio.run(
                    process_feed(
                        FeedRequest(
                            target_language="en",
                            strictness=Strictness.BALANCED,
                            include_demo=True,
                            include_live=False,
                        )
                    )
                )
                self.assertGreater(res.stats.total_ingested, 10)
                self.assertGreater(res.stats.duplicates_removed, 0)
                self.assertGreater(res.stats.noise_filtered, 0)
                self.assertGreater(res.stats.translated_count, 0)
                self.assertEqual(len({p.id for p in res.original_posts}), len(res.original_posts))

                client = TestClient(app)
                health = client.get("/api/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json()["status"], "ok")

                api_res = client.post(
                    "/api/feed/process",
                    json={"target_language": "en", "strictness": "balanced", "include_demo": True, "include_live": False},
                )
                self.assertEqual(api_res.status_code, 200)
                body = api_res.json()
                self.assertEqual(body["stats"]["original_kept"], len(body["original_posts"]))

                tr_res = client.post(
                    "/api/translate",
                    json={"text": "Nuevo informe del Observatorio Europeo del Clima", "target_language": "en"},
                )
                self.assertEqual(tr_res.status_code, 200)
                self.assertTrue(tr_res.json()["is_translated"])
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_compose_bookmarks_endorsements_notes_and_oauth_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "test_samvad.db")
            try:
                from app.services.ratelimit import clear_rate_limits
                clear_rate_limits()
                client = TestClient(app)
                reg = client.post(
                    "/api/auth/register",
                    json={"username": "composetester", "password": "strongpassword123"},
                )
                self.assertEqual(reg.status_code, 200)

                # OAuth / account status endpoints should return 200 cleanly
                self.assertEqual(client.get("/api/account/status").status_code, 200)
                self.assertEqual(client.get("/api/oauth/status").status_code, 200)

                # Noise post rejected at compose time
                bad_noise = client.post(
                    "/api/posts/compose",
                    json={"text": "AIRDROP LIVE! Claim your $NOVA 100x gem! Like & RT and comment WIN!! #crypto #gem #airdrop #web3 #promo"},
                )
                self.assertEqual(bad_noise.status_code, 422)

                # Valid original post published and returned in feed
                good_post = client.post(
                    "/api/posts/compose",
                    json={
                        "author": "Test Reporter",
                        "author_handle": "@testreporter",
                        "text": "CERN open data release 2026 shows 18.4% more collision telemetry archived at https://home.cern/open-data",
                        "target_language": "en",
                    },
                )
                self.assertEqual(good_post.status_code, 200)
                post_id = good_post.json()["post_id"]
                self.assertGreaterEqual(good_post.json()["fact_score"], 60)

                # Duplicate of the newly published post rejected with 409
                dup_post = client.post(
                    "/api/posts/compose",
                    json={
                        "text": "CERN open data release 2026 shows 18.4% more collision telemetry archived at https://home.cern/open-data?utm_source=x",
                    },
                )
                self.assertEqual(dup_post.status_code, 409)

                # Bookmark, endorse, follow, and Community Note
                bm = client.post(f"/api/posts/{post_id}/bookmark")
                self.assertEqual(bm.status_code, 200)
                self.assertTrue(bm.json()["bookmarked"])

                end = client.post(f"/api/posts/{post_id}/endorse")
                self.assertEqual(end.status_code, 200)
                self.assertEqual(end.json()["endorsements"], 1)

                note = client.post(
                    f"/api/posts/{post_id}/notes",
                    json={"author": "Verifier", "note_text": "Verified against CERN official portal dataset.", "source_url": "https://home.cern"},
                )
                self.assertEqual(note.status_code, 200)

                follow = client.post("/api/authors/follow", json={"author_handle": "@testreporter"})
                self.assertEqual(follow.status_code, 200)
                self.assertTrue(follow.json()["following"])

                feed = client.post("/api/feed/process", json={"target_language": "en", "include_demo": True, "include_live": False})
                self.assertEqual(feed.status_code, 200)
                data = feed.json()
                self.assertGreater(len(data["trending_topics"]), 0)
                matched = next((p for p in data["original_posts"] if p["id"] == post_id), None)
                self.assertIsNotNone(matched)
                self.assertTrue(matched["bookmarked"])
                self.assertTrue(matched["followed_author"])
                self.assertEqual(matched["endorsements"], 1)
                self.assertEqual(len(matched["community_notes"]), 1)
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_natural_log_sleep_per_session_and_wake(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "sleep_samvad.db")
            try:
                # Verify exact natural log progression: base * (1 + ln(session_count))
                s1 = compute_sleep_duration_seconds(1, base_seconds=BASE_SLEEP_SECONDS)
                s2 = compute_sleep_duration_seconds(2, base_seconds=BASE_SLEEP_SECONDS)
                s3 = compute_sleep_duration_seconds(3, base_seconds=BASE_SLEEP_SECONDS)
                self.assertEqual(s1, BASE_SLEEP_SECONDS)
                self.assertEqual(s2, int(round(BASE_SLEEP_SECONDS * (1.0 + math.log(2)))))
                self.assertEqual(s3, int(round(BASE_SLEEP_SECONDS * (1.0 + math.log(3)))))
                self.assertGreater(s2 - s1, s3 - s2)  # diminishing increments via ln

                # Same session id is idempotent (does not double-increment)
                t0 = datetime.now(timezone.utc)
                r1 = record_post_view("th-101", "sess-A", now=t0)
                r1_repeat = record_post_view("th-101", "sess-A", now=t0 + timedelta(seconds=10))
                self.assertTrue(r1["incremented"])
                self.assertFalse(r1_repeat["incremented"])
                self.assertEqual(r1_repeat["view_sessions"], 1)

                # Different session increments view_sessions and extends sleep duration by ln
                r2 = record_post_view("th-101", "sess-B", now=t0 + timedelta(hours=1))
                self.assertTrue(r2["incremented"])
                self.assertEqual(r2["view_sessions"], 2)
                self.assertEqual(r2["sleep_seconds"], s2)

                # Pipeline hides sleeping post from original_posts and exposes it in sleeping_posts
                from app.services.ratelimit import clear_rate_limits
                clear_rate_limits()
                client = TestClient(app)
                reg = client.post(
                    "/api/auth/register",
                    json={"username": "sleeptester", "password": "strongpassword123"},
                )
                self.assertEqual(reg.status_code, 200)
                v_resp = client.post("/api/posts/ms-201/view", json={"session_id": "sess-api-1"})
                self.assertEqual(v_resp.status_code, 200)
                self.assertEqual(v_resp.json()["view_sessions"], 1)

                feed1 = client.post("/api/feed/process", json={"target_language": "en", "include_demo": True, "include_live": False}).json()
                awake_ids = {p["id"] for p in feed1["original_posts"]}
                sleep_ids = {p["id"] for p in feed1["sleeping_posts"]}
                self.assertNotIn("ms-201", awake_ids)
                self.assertIn("ms-201", sleep_ids)
                self.assertEqual(feed1["stats"]["sleeping_count"], len(feed1["sleeping_posts"]))

                # Waking post restores it to original_posts with view_sessions preserved
                w_resp = client.post("/api/posts/ms-201/wake")
                self.assertEqual(w_resp.status_code, 200)
                self.assertTrue(w_resp.json()["woken"])

                feed2 = client.post("/api/feed/process", json={"target_language": "en", "include_demo": True, "include_live": False}).json()
                awake_ids_2 = {p["id"] for p in feed2["original_posts"]}
                self.assertIn("ms-201", awake_ids_2)
                woken_post = next(p for p in feed2["original_posts"] if p["id"] == "ms-201")
                self.assertEqual(woken_post["view_sessions"], 1)
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_trending_heatmap_prefers_special_names_uncommon_words_and_handles(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "heatmap_samvad.db")
            try:
                posts = [
                    RawPost(
                        id="hm-1",
                        platform=Platform.MASTODON,
                        author="CERN Lab",
                        author_handle="@cern_official",
                        text="People today really should stop thinking about trivial things while CERN measured higher proton luminosity.",
                    ),
                    RawPost(
                        id="hm-2",
                        platform=Platform.BLUESKY,
                        author="PG Core",
                        author_handle="@pg_core.bsky.social",
                        text="Everyone this morning watching videos actually noticed PostgreSQL 18 vacuuming photovoltaic telemetry faster with @cern_official #Superconductivity.",
                    ),
                ]
                res = asyncio.run(
                    process_feed(
                        FeedRequest(
                            target_language="en",
                            include_demo=False,
                            include_live=False,
                            custom_posts=posts,
                            min_fact_score=0,
                        )
                    )
                )
                topics = [t.topic for t in res.trending_topics]
                lowered = {t.lower() for t in topics}
                for trivial in ("people", "today", "really", "should", "thinking", "things", "everyone", "morning", "watching", "videos", "actually"):
                    self.assertNotIn(trivial, lowered)
                # Subject heatmap stays clean (no @handles or #hashtags mixed in)
                self.assertFalse(any(t.startswith(("@", "#")) for t in topics))
                self.assertTrue(any("CERN" in t or "PostgreSQL" in t for t in topics))
                self.assertTrue(any(w in lowered for w in ("luminosity", "photovoltaic")))

                # Secondary Handles & Hashtags heatmap holds @handles and #hashtags
                social = [t.topic for t in res.trending_handles_tags]
                self.assertTrue(any("@cern_official" in t for t in social))
                self.assertTrue(any("@pg_core.bsky.social" in t for t in social))
                self.assertTrue(any("#Superconductivity" in t for t in social))
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_exponential_flood_limiter_and_timeouts(self) -> None:
        from app.services.store import (
            FLOOD_BASE_TIMEOUT_SECONDS,
            FLOOD_MAX_TIMEOUT_SECONDS,
            list_source_rate_limits,
            record_source_flood,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "flood_samvad.db")
            try:
                # 1. Verify exact exponential timeout progression & poll idempotency
                t0 = datetime.now(timezone.utc)
                s1 = record_source_flood("rss:arxiv", suppressed_count=4, now=t0)
                self.assertEqual(s1["strikes"], 1)
                self.assertEqual(s1["timeout_seconds"], FLOOD_BASE_TIMEOUT_SECONDS)  # 15m

                # Repeated poll while timed out must NOT escalate strikes
                s1_poll = record_source_flood("rss:arxiv", suppressed_count=5, now=t0 + timedelta(minutes=2))
                self.assertTrue(s1_poll["already_timed_out"])
                self.assertEqual(s1_poll["strikes"], 1)

                # After timeout expires, next flood escalates exponentially: 30m -> 1h -> 2h
                t1 = t0 + timedelta(seconds=FLOOD_BASE_TIMEOUT_SECONDS + 5)
                s2 = record_source_flood("rss:arxiv", suppressed_count=4, now=t1)
                self.assertEqual(s2["strikes"], 2)
                self.assertEqual(s2["timeout_seconds"], FLOOD_BASE_TIMEOUT_SECONDS * 2)

                t2 = t1 + timedelta(seconds=FLOOD_BASE_TIMEOUT_SECONDS * 2 + 5)
                s3 = record_source_flood("rss:arxiv", suppressed_count=4, now=t2)
                self.assertEqual(s3["strikes"], 3)
                self.assertEqual(s3["timeout_seconds"], FLOOD_BASE_TIMEOUT_SECONDS * 4)

                # After 24h quiet, strikes decay back to 1
                t_quiet = t2 + timedelta(hours=25)
                s_reset = record_source_flood("rss:arxiv", suppressed_count=3, now=t_quiet)
                self.assertEqual(s_reset["strikes"], 1)
                self.assertLessEqual(s_reset["timeout_seconds"], FLOOD_MAX_TIMEOUT_SECONDS)

                # 2. End-to-end pipeline enforcement against a flooding account (5 distinct topics)
                flood_texts = [
                    "Exoplanet spectroscopy reveals sodium vapor clouds orbiting a warm Neptune star system.",
                    "Deep-sea hydrothermal vents host previously unknown chemosynthetic tube worm colonies.",
                    "Solid-state lithium ceramic electrolytes withstand two thousand rapid charging cycles.",
                    "Post-quantum lattice cryptography benchmarks show sub-millisecond TLS handshake times.",
                    "Municipal rail electrification reduced metropolitan commuter diesel emissions by forty percent.",
                ]
                flood_posts = [
                    RawPost(
                        id=f"flood-{i}",
                        platform=Platform.RSS,
                        author="FloodWire",
                        author_handle="FloodWire",
                        text=txt,
                    )
                    for i, txt in enumerate(flood_texts, start=1)
                ]
                normal_post = RawPost(
                    id="normal-1",
                    platform=Platform.BLUESKY,
                    author="Normal Author",
                    author_handle="@normal.bsky.social",
                    text="Ocean temperature measurements from North Atlantic buoys show steady autumn cooling.",
                )

                # First refresh: flooding source capped to 1 top post, 4 suppressed, Strike 1 timeout set
                res1 = asyncio.run(
                    process_feed(
                        FeedRequest(
                            target_language="en",
                            include_demo=False,
                            include_live=False,
                            custom_posts=[*flood_posts, normal_post],
                            min_fact_score=0,
                        )
                    )
                )
                kept_flood_1 = [p for p in res1.original_posts if p.author == "FloodWire"]
                kept_normal_1 = [p for p in res1.original_posts if p.author == "Normal Author"]
                self.assertEqual(len(kept_flood_1), 1)
                self.assertEqual(len(kept_normal_1), 1)
                flood_noise_1 = [n for n in res1.filtered_noise if "Flood limited" in n.reason]
                self.assertEqual(len(flood_noise_1), 4)
                self.assertIn("rss:floodwire", list_source_rate_limits())

                # Second refresh while in timeout: flooding source held at 0 posts, normal author unaffected
                res2 = asyncio.run(
                    process_feed(
                        FeedRequest(
                            target_language="en",
                            include_demo=False,
                            include_live=False,
                            custom_posts=[*flood_posts, normal_post],
                            min_fact_score=0,
                        )
                    )
                )
                kept_flood_2 = [p for p in res2.original_posts if p.author == "FloodWire"]
                kept_normal_2 = [p for p in res2.original_posts if p.author == "Normal Author"]
                self.assertEqual(len(kept_flood_2), 0)
                self.assertEqual(len(kept_normal_2), 1)
                self.assertEqual(list_source_rate_limits()["rss:floodwire"]["strikes"], 1)

                # 3. SDK channels & curated RSS sites are soft-capped per refresh without exponential lockout
                sdk_topics = [
                    "Visualizing Fourier series epicycles on complex periodic waveforms.",
                    "Quaternions and four-dimensional hypersphere rotations explained geometrically.",
                    "Information entropy bounds for optimal prefix compression codes.",
                    "Navier-Stokes vorticity conservation along incompressible fluid streamlines.",
                    "RSA modular exponentiation and Euler totient group orbits.",
                ]
                sdk_batch = [
                    RawPost(
                        id=f"sdk-yt-{i}",
                        platform=Platform.RSS,
                        author="3Blue1Brown",
                        author_handle="@3blue1brown",
                        text=txt,
                        metadata={"sdk_connector_id": "starter-yt-3b1b", "topic": "Science"},
                    )
                    for i, txt in enumerate(sdk_topics, start=1)
                ]
                for _ in range(2):
                    sdk_res = asyncio.run(
                        process_feed(
                            FeedRequest(
                                target_language="en",
                                include_demo=False,
                                include_live=False,
                                custom_posts=sdk_batch,
                                min_fact_score=0,
                            )
                        )
                    )
                    kept_sdk = [p for p in sdk_res.original_posts if p.author == "3Blue1Brown"]
                    self.assertEqual(len(kept_sdk), 3)
                self.assertNotIn("rss:@3blue1brown", list_source_rate_limits())

                # 4. With flood_limit=False (default UI mode), all 5 videos arrive with 0 flood filtering
                unrestricted_res = asyncio.run(
                    process_feed(
                        FeedRequest(
                            target_language="en",
                            include_demo=False,
                            include_live=False,
                            flood_limit=False,
                            custom_posts=sdk_batch,
                            min_fact_score=0,
                        )
                    )
                )
                self.assertEqual(len(unrestricted_res.original_posts), 5)
                self.assertEqual([n for n in unrestricted_res.filtered_noise if "Flood" in n.reason], [])
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_compose_rich_creator_options_thread_topic_quote_and_media(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "test_samvad.db")
            try:
                from app.services.ratelimit import clear_rate_limits
                clear_rate_limits()
                client = TestClient(app)
                reg = client.post(
                    "/api/auth/register",
                    json={"username": "editorialtester", "password": "strongpassword123"},
                )
                self.assertEqual(reg.status_code, 200)
                tiny_png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
                resp = client.post(
                    "/api/posts/compose",
                    json={
                        "author": "Editorial Desk",
                        "author_handle": "editorialdesk",
                        "headline": "Grid-Scale Sodium Batteries Pass 2,500 Cycle Audit",
                        "topic": "#Energy",
                        "text": "Independent laboratory telemetry confirms 91.4% capacity retention at 0C across 2,500 full discharge cycles.",
                        "source_url": "https://nature.com/articles/sodium-grid-2026",
                        "quoted_text": "Thermal runaway thresholds exceeded lithium-iron-phosphate baselines by 42 degrees Celsius.",
                        "images": [tiny_png, "https://images.example.org/cell-chart.png"],
                        "thread_parts": [
                            "Part 2: Manufacturing cost per kWh fell 27% once cathode supply chains moved off cobalt and nickel.",
                            "Part 3: Utility-scale pilot deployments are scheduled for Q4 across three regional grids.",
                        ],
                        "notes_policy": "sources_only",
                        "language": "en",
                        "target_language": "en",
                    },
                )
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertTrue(body["created"])
                self.assertEqual(body["topic"], "Energy")
                self.assertEqual(body["thread_count"], 2)
                self.assertGreaterEqual(body["fact_score"], 60)

                feed = client.post(
                    "/api/feed/process",
                    json={"target_language": "en", "include_demo": False, "include_live": False},
                )
                self.assertEqual(feed.status_code, 200)
                matched = next((p for p in feed.json()["original_posts"] if p["id"] == body["post_id"]), None)
                self.assertIsNotNone(matched)
                self.assertEqual(matched["author_handle"], "@editorialdesk")
                self.assertEqual(matched["topic"], "Energy")
                self.assertEqual(matched["notes_policy"], "sources_only")
                self.assertIn("Grid-Scale Sodium Batteries", matched["original_text"])
                self.assertIn("Thermal runaway thresholds", matched["quoted_text"])
                self.assertEqual(len(matched["media"]), 2)
                self.assertEqual(len(matched["comments"]), 2)
                self.assertIn("https://nature.com/articles/sodium-grid-2026", matched["external_urls"])
                # Never fabricate fake views or claim live grounding when deterministic heuristic ran
                self.assertEqual(matched["engagement"]["views"], 0)
                self.assertFalse(matched["fact_grounded"])
                self.assertEqual(matched["grounded_sources"], [])
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_no_fake_views_synthesized_in_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "test_samvad.db")
            try:
                raw = RawPost(
                    id="honest-1",
                    platform=Platform.BLUESKY,
                    author="Real Author",
                    author_handle="@real.bsky.social",
                    author_followers=50_000,
                    likes=400,
                    reposts=90,
                    views=0,
                    text="Published a detailed benchmark of SQLite WAL mode concurrency across 32 threads at https://sqlite.org/wal.html",
                    external_urls=["https://sqlite.org/wal.html"],
                )
                res = asyncio.run(
                    process_feed(
                        FeedRequest(
                            target_language="en",
                            include_demo=False,
                            include_live=False,
                            custom_posts=[raw],
                            min_fact_score=0,
                        )
                    )
                )
                self.assertEqual(len(res.original_posts), 1)
                self.assertEqual(res.original_posts[0].engagement["views"], 0)
                self.assertFalse(res.original_posts[0].fact_grounded)
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_public_translation_recovers_from_429_and_rejects_junk(self) -> None:
        from unittest.mock import patch
        import httpx
        from app.services import translator as tr_mod

        class _MockResp:
            def __init__(self, status_code: int, json_data=None) -> None:
                self.status_code = status_code
                self._json = json_data

            def json(self):
                if isinstance(self._json, Exception):
                    raise self._json
                return self._json

        tr_mod._TRANSLATION_CACHE.clear()
        tr_mod._LLM_COOLDOWN_UNTIL.clear()

        async def fake_post(self, url, params=None, data=None, json=None):
            if "translate.googleapis.com/translate_a/t" in url:
                return _MockResp(429, ValueError("HTML block"))
            if "clients5.google.com/translate_a/t" in url:
                return _MockResp(200, [["यह एक परीक्षण समाचार है", "en"]])
            return _MockResp(429, ValueError("blocked"))

        async def fake_get_junk(self, url, params=None):
            return _MockResp(200, {"responseStatus": 200, "responseData": {"translatedText": "Test123"}})

        try:
            with patch.object(httpx.AsyncClient, "post", fake_post), patch.object(httpx.AsyncClient, "get", fake_get_junk):
                # MyMemory returning ASCII "Test123" for Hindi must be rejected
                junk = asyncio.run(_mymemory_translate("Hello world", "en", "hi"))
                self.assertIsNone(junk)

                # Primary translate_a/t recovers via clients5 dict-chrome-ex endpoint cleanly
                translated, src, is_tr, engine = asyncio.run(
                    translate_text("This is a verified news test from London", target_language="hi")
                )
                self.assertEqual(src, "en")
                self.assertTrue(is_tr)
                self.assertEqual(engine, "google-web-translate")
                self.assertEqual(translated, "यह एक परीक्षण समाचार है")

                # Partial glossary corruption must NOT return fake Spanish for English text
                async def fake_all_down(self, url, params=None, data=None, json=None):
                    return _MockResp(429)

                async def fake_mm_down(self, url, params=None):
                    return _MockResp(429)

                with patch.object(httpx.AsyncClient, "post", fake_all_down), patch.object(httpx.AsyncClient, "get", fake_mm_down):
                    untr, _, untr_flag, untr_engine = asyncio.run(
                        translate_text("Science updates with new mission data today", target_language="es")
                    )
                    self.assertFalse(untr_flag)
                    self.assertEqual(untr_engine, "translation-unavailable")
                    self.assertEqual(untr, "Science updates with new mission data today")
        finally:
            tr_mod._TRANSLATION_CACHE.clear()
            tr_mod._LLM_COOLDOWN_UNTIL.clear()

    def test_multi_angle_alternate_sources_preserved_on_cluster(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev = os.environ.get("SAMVAD_DB_PATH")
            os.environ["SAMVAD_DB_PATH"] = str(Path(tmpdir) / "angles.db")
            try:
                shared_url = "https://europa.eu/energy/grid-2026-audit"
                primary = RawPost(
                    id="angle-rss-1",
                    platform=Platform.RSS,
                    author="BBC World",
                    author_handle="bbc_world",
                    url=shared_url,
                    created_at="2026-12-25T10:00:00Z",
                    text=f"European solar grid output hit 29.1 percent in regional audit {shared_url}",
                    external_urls=[shared_url],
                )
                secondary = RawPost(
                    id="angle-bsky-1",
                    platform=Platform.BLUESKY,
                    author="Energy Watch",
                    author_handle="@energy.bsky.social",
                    url="https://bsky.app/profile/energy.bsky.social/post/1",
                    created_at="2026-12-25T10:15:00Z",
                    text=f"Grid storage audit shows European solar output reached 29.1 percent with lower curtailment {shared_url}",
                    external_urls=[shared_url],
                )
                res = asyncio.run(
                    process_feed(
                        FeedRequest(
                            target_language="en",
                            include_demo=False,
                            include_live=False,
                            custom_posts=[primary, secondary],
                            min_fact_score=0,
                        )
                    )
                )
                self.assertEqual(len(res.original_posts), 1)
                self.assertEqual(res.original_posts[0].duplicate_count, 1)
                self.assertEqual(len(res.original_posts[0].alternate_sources), 1)
                alt = res.original_posts[0].alternate_sources[0]
                self.assertEqual(alt.platform, Platform.BLUESKY)
                self.assertEqual(alt.author, "Energy Watch")
                self.assertIn("lower curtailment", alt.text)
            finally:
                if prev is None:
                    os.environ.pop("SAMVAD_DB_PATH", None)
                else:
                    os.environ["SAMVAD_DB_PATH"] = prev

    def test_article_reader_extracts_clean_content_and_blocks_ssrf(self) -> None:
        from unittest.mock import patch
        import httpx
        from app.services import reader as reader_mod

        client = TestClient(app)
        for bad_url in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data"):
            bad_resp = client.post("/api/articles/extract", json={"url": bad_url, "target_language": "en"})
            self.assertEqual(bad_resp.status_code, 400)

        class _HtmlResp:
            def __init__(self, html_text: str) -> None:
                self.status_code = 200
                self.headers = {"content-type": "text/html; charset=utf-8"}
                self.text = html_text

        sample_html = """<!doctype html>
        <html>
          <head>
            <meta property="og:title" content="Deep Fusion Telemetry Report 2026" />
            <meta property="og:site_name" content="Science Desk" />
            <meta name="author" content="Dr. Elena Vance" />
            <script>window.secretTracker = true;</script>
          </head>
          <body>
            <nav>Home | Subscribe | Sign in</nav>
            <article>
              <h1>Deep Fusion Telemetry Report 2026</h1>
              <p>Researchers verified continuous plasma confinement stability across twelve diagnostic runs during December.</p>
              <p>Open diagnostic datasets and sensor calibrations were released for independent replication across universities.</p>
            </article>
            <footer>Copyright 2026 Footer Noise</footer>
          </body>
        </html>"""

        async def fake_get_article(self, url, **kwargs):
            return _HtmlResp(sample_html)

        reader_mod._ARTICLE_CACHE.clear()
        with (
            patch("app.services.reader.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]),
            patch.object(httpx.AsyncClient, "get", fake_get_article),
        ):
            ok_resp = client.post(
                "/api/articles/extract",
                json={"url": "https://example.org/fusion-report", "target_language": "en"},
            )
            self.assertEqual(ok_resp.status_code, 200)
            payload = ok_resp.json()
            self.assertEqual(payload["title"], "Deep Fusion Telemetry Report 2026")
            self.assertEqual(payload["site_name"], "Science Desk")
            self.assertEqual(payload["byline"], "Dr. Elena Vance")
            self.assertEqual(len(payload["paragraphs"]), 2)
            joined = " ".join(payload["paragraphs"])
            self.assertNotIn("secretTracker", joined)
            self.assertNotIn("Footer Noise", joined)

    def test_signal_digest_groups_beats_and_ranks_corroborated_stories(self) -> None:
        client = TestClient(app)
        resp = client.post(
            "/api/feed/digest",
            json={
                "target_language": "en",
                "stats": {"total_ingested": 28, "duplicates_removed": 6, "noise_filtered": 4},
                "posts": [
                    {
                        "id": "p1",
                        "author": "BBC World",
                        "platform": "rss",
                        "topic": "World",
                        "fact_score": 88,
                        "duplicate_count": 2,
                        "signal_score": 90,
                        "translated_text": "Global Grid Treaty Signed\n\nOver 40 nations ratified clean grid interconnection standards today.",
                        "external_urls": ["https://bbc.co.uk/news/grid"],
                    },
                    {
                        "id": "p2",
                        "author": "NASA",
                        "platform": "rss",
                        "topic": "Space",
                        "fact_score": 94,
                        "duplicate_count": 0,
                        "signal_score": 95,
                        "translated_text": "Artemis Telemetry Milestone — Engineers completed optical comms tests across lunar orbit.",
                        "external_urls": ["https://nasa.gov/artemis"],
                    },
                ],
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total_stories"], 2)
        self.assertEqual(data["corroborated_count"], 1)
        self.assertIn("6 duplicates clustered", data["summary"])
        beats = [sec["beat"] for sec in data["sections"]]
        self.assertIn("World & Policy", beats)
        self.assertIn("Science & Space", beats)
        world_item = next(sec["items"][0] for sec in data["sections"] if sec["beat"] == "World & Policy")
        self.assertEqual(world_item["corroborated_sources"], 3)
        self.assertEqual(world_item["title"], "Global Grid Treaty Signed")


if __name__ == "__main__":
    unittest.main()
