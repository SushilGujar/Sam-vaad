from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.schemas import FactBreakdown, Platform, ProcessedPost  # noqa: E402
from app.services.blender import blend_feed_posts, build_taste_profile  # noqa: E402
from app.services.connectors import _select_rotating_rss_feeds  # noqa: E402


def _make_post(
    pid: str,
    platform: Platform,
    author: str,
    text: str,
    *,
    views: int = 0,
    likes: int = 0,
    fact_score: int = 65,
    age_hours: float = 1.0,
    topic: str = "",
    url: str = "",
) -> ProcessedPost:
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    created = (now - timedelta(hours=age_hours)).isoformat()
    return ProcessedPost(
        id=pid,
        platform=platform,
        author=author,
        author_handle=f"@{author.lower().replace(' ', '')}",
        url=url,
        created_at=created,
        original_text=text,
        canonical_text=text,
        detected_language="en",
        target_language="en",
        translated_text=text,
        is_translated=False,
        translation_engine="passthrough",
        originality_status="original",
        signal_score=85,
        fact_score=fact_score,
        fact_tier="Cited",
        fact_engine="citation-heuristic",
        fact_summary="Source cue",
        fact_breakdown=FactBreakdown(
            source_credibility=10,
            citation_support=22,
            claim_specificity=18,
            corroboration_bonus=0,
            sensationalism_penalty=0,
        ),
        external_urls=[url] if url else [],
        engagement={"likes": likes, "reposts": 0, "replies": 0, "views": views},
        topic=topic or None,
    )


class TestFeedBlender(unittest.TestCase):
    def test_interleaves_platforms_despite_x_view_scale(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        # X has huge raw view counts; Mastodon/Bluesky/RSS have 0 views
        posts = [
            _make_post("x1", Platform.X, "Alice", "New open weights benchmark results for compact transformers.", views=250_000, likes=5000, fact_score=78),
            _make_post("x2", Platform.X, "Bob", "Chip foundry yield curves improved across 2nm wafers.", views=190_000, likes=4200, fact_score=76),
            _make_post("x3", Platform.X, "Carol", "Battery electrolyte thermal testing published by energy lab.", views=150_000, likes=3100, fact_score=75),
            _make_post("m1", Platform.MASTODON, "Dina", "Deep sea hydrothermal vents host unexpected mineral ecosystems.", views=0, likes=45, fact_score=70, topic="Science"),
            _make_post("b1", Platform.BLUESKY, "Eli", "Urban transit ridership hit a decade high after rail expansion.", views=0, likes=80, fact_score=68, topic="World"),
            _make_post("r1", Platform.RSS, "Quanta Magazine", "Mathematicians resolve a forty year old prime spacing conjecture.", views=0, likes=0, fact_score=82, topic="Science", url="https://quantamagazine.org/primes"),
        ]
        blended = blend_feed_posts(posts, now_dt=now)
        top4_platforms = [p.platform for p in blended[:4]]
        # Top 4 slots should represent all 4 distinct platforms rather than stacking X back-to-back
        self.assertEqual(len(set(top4_platforms)), 4)

    def test_spaces_out_same_topic_cluster_with_mmr(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        posts = [
            _make_post("t1", Platform.X, "A1", "Quantum error correction milestone achieved on superconducting qubits.", fact_score=82),
            _make_post("t2", Platform.BLUESKY, "A2", "Superconducting qubits reach quantum error correction threshold in lab.", fact_score=81),
            _make_post("t3", Platform.MASTODON, "A3", "Quantum error correction paper details superconducting qubit fidelity.", fact_score=80),
            _make_post("d1", Platform.RSS, "Aeon", "How medieval guilds shaped modern cooperative architecture in Europe.", fact_score=72),
            _make_post("d2", Platform.REDDIT, "u/botanist", "Alpine glaciers reveal preserved timber structures from bronze age.", fact_score=71),
        ]
        blended = blend_feed_posts(posts, now_dt=now)
        # First two posts should not both be about quantum error correction
        first_two_quantum = sum(1 for p in blended[:2] if "quantum" in p.original_text.lower())
        self.assertEqual(first_two_quantum, 1)

    def test_taste_profile_boosts_endorsed_topics_and_downranks_hidden(self) -> None:
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        liked = _make_post("p_like", Platform.RSS, "Quanta", "Astrophysics telescope reveals exoplanet atmosphere chemistry.", fact_score=70)
        hidden = _make_post("p_hide", Platform.RSS, "Wire", "Celebrity yacht auction breaks luxury market records.", fact_score=70)
        cand_good = _make_post("c_good", Platform.BLUESKY, "Astronomer", "New exoplanet atmosphere spectroscopy from orbital telescope.", fact_score=65)
        cand_bad = _make_post("c_bad", Platform.BLUESKY, "Gossip", "Luxury yacht auction draws celebrity bidders in Monaco.", fact_score=65)

        taste = build_taste_profile(
            [liked, hidden],
            bookmarked_ids={"p_like"},
            endorsements_map={"p_like": 2},
            followed_handles=set(),
            hidden_ids={"p_hide"},
        )
        blended = blend_feed_posts([cand_bad, cand_good], now_dt=now, taste=taste)
        self.assertEqual(blended[0].id, "c_good")

    def test_rotating_rss_beats_cover_four_distinct_sources_and_rotate(self) -> None:
        s1 = _select_rotating_rss_feeds()
        s2 = _select_rotating_rss_feeds()
        self.assertEqual(len(s1), 4)
        self.assertEqual(len({label for _, label, _ in s1}), 4)
        self.assertNotEqual([u for u, _, _ in s1], [u for u, _, _ in s2])


if __name__ == "__main__":
    unittest.main()
