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
from app.services.dedup import canonicalize_url, deduplicate_posts  # noqa: E402
from app.services.fact_scorer import score_factuality_deterministic  # noqa: E402
from app.services.noise_filter import evaluate_noise  # noqa: E402
from app.services.pipeline import process_feed  # noqa: E402
from app.services.store import BASE_SLEEP_SECONDS, compute_sleep_duration_seconds, record_post_view  # noqa: E402
from app.services.translator import detect_language, translate_text  # noqa: E402


class TestVerityFeedPipeline(unittest.TestCase):
    def test_canonicalize_url_strips_tracking(self) -> None:
        raw = "https://www.Europa.eu/energy/report/?utm_source=x&fbclid=IwAR99&keep=1#top"
        self.assertEqual(canonicalize_url(raw), "https://europa.eu/energy/report?keep=1")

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
        self.assertIn(tier_cited, ("Verified High", "Mostly Factual"))
        self.assertIn(tier_rumor, ("Mixed / Unverified", "Low Credibility"))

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
                client = TestClient(app)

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
                client = TestClient(app)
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


if __name__ == "__main__":
    unittest.main()
