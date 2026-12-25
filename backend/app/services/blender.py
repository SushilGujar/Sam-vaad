from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

from app.schemas import Platform, ProcessedPost

_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u00c0-\u024f]{3,}")
_STOPWORDS: Set[str] = {
    "the", "and", "for", "that", "this", "with", "from", "your", "have", "are",
    "was", "were", "will", "would", "could", "should", "about", "into", "over",
    "after", "before", "between", "their", "there", "these", "those", "which",
    "while", "where", "when", "what", "more", "most", "some", "such", "than",
    "then", "them", "they", "been", "being", "also", "just", "only", "very",
    "here", "http", "https", "www", "com", "org", "net", "html", "new", "now",
    "out", "how", "why", "who", "all", "any", "can", "not", "but", "you", "our",
}


@dataclass
class TasteProfile:
    positive_terms: Dict[str, float] = field(default_factory=dict)
    negative_terms: Dict[str, float] = field(default_factory=dict)
    preferred_authors: Set[str] = field(default_factory=set)
    disliked_authors: Set[str] = field(default_factory=set)


def _extract_tokens(text: str, topic: Optional[str] = None) -> Set[str]:
    blob = f"{topic or ''} {text or ''}".lower()
    tokens = {tok for tok in _TOKEN_RE.findall(blob) if tok not in _STOPWORDS}
    return tokens


def _primary_domain(post: ProcessedPost) -> str:
    candidates = list(post.external_urls or [])
    if post.url:
        candidates.append(post.url)
    for raw in candidates:
        try:
            host = urlparse(raw).netloc.lower()
            if host.startswith("www."):
                host = host[4:]
            if host:
                return host
        except Exception:
            continue
    return ""


def _author_key(post: ProcessedPost) -> str:
    ident = (post.author_handle or post.author or post.platform.value).strip().lower()
    return f"{post.platform.value}:{ident}"


def _classify_format(post: ProcessedPost) -> str:
    media = post.media or []
    if any(m.get("type") in {"image", "video", "video_poster"} for m in media):
        return "visual"
    text_len = len((post.translated_text or post.original_text or "").strip())
    if text_len >= 340 or (post.quoted_text and len(post.quoted_text.strip()) > 30):
        return "deep"
    return "quick"


def _real_engagement_score(post: ProcessedPost) -> float:
    eng = post.engagement or {}
    views = max(0, int(eng.get("views", 0) or 0))
    likes = max(0, int(eng.get("likes", 0) or 0))
    reposts = max(0, int(eng.get("reposts", 0) or 0))
    replies = max(0, int(eng.get("replies", 0) or 0))
    metric = views if views > 0 else (likes + reposts * 2 + replies * 2)
    if metric <= 0:
        return 0.0
    return math.log10(metric + 1.0)


def _freshness_score(post: ProcessedPost, now_dt: datetime) -> float:
    """Smooth exponential recency decay (half-life ~14 hours)."""
    try:
        dt = datetime.fromisoformat(str(post.created_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_hours = max(0.0, (now_dt - dt).total_seconds() / 3600.0)
        return math.exp(-age_hours / 20.0)
    except Exception:
        return 0.35


def build_taste_profile(
    posts: Sequence[ProcessedPost],
    *,
    bookmarked_ids: Set[str],
    endorsements_map: Dict[str, int],
    followed_handles: Set[str],
    hidden_ids: Set[str],
) -> TasteProfile:
    """
    Build an honest, local taste profile strictly from explicit user actions:
    saves, endorsements, follows (positive) and hides (negative).
    """
    pos_counts: Counter = Counter()
    neg_counts: Counter = Counter()
    preferred_authors: Set[str] = {h.strip().lower() for h in followed_handles if h and h.strip()}
    disliked_authors: Set[str] = set()

    for p in posts:
        tokens = _extract_tokens(p.canonical_text or p.original_text, p.topic)
        handle = (p.author_handle or "").strip().lower()
        is_pos = (
            p.id in bookmarked_ids
            or int(endorsements_map.get(p.id, 0) or 0) > 0
            or (handle and handle in preferred_authors)
        )
        is_neg = p.id in hidden_ids

        if is_pos:
            weight = 1.0
            if p.id in bookmarked_ids:
                weight += 1.0
            if int(endorsements_map.get(p.id, 0) or 0) > 0:
                weight += 0.8
            for tok in tokens:
                pos_counts[tok] += weight
            if handle:
                preferred_authors.add(handle)
        elif is_neg:
            for tok in tokens:
                neg_counts[tok] += 1.2
            if handle:
                disliked_authors.add(handle)

    pos_max = max(pos_counts.values(), default=1.0)
    neg_max = max(neg_counts.values(), default=1.0)
    return TasteProfile(
        positive_terms={k: min(1.0, v / pos_max) for k, v in pos_counts.most_common(60)},
        negative_terms={k: min(1.0, v / neg_max) for k, v in neg_counts.most_common(40)},
        preferred_authors=preferred_authors,
        disliked_authors=disliked_authors,
    )


def _taste_adjustment(post: ProcessedPost, tokens: Set[str], taste: Optional[TasteProfile]) -> float:
    if taste is None:
        return 0.0
    adj = 0.0
    handle = (post.author_handle or "").strip().lower()
    if handle and handle in taste.preferred_authors:
        adj += 0.12
    if handle and handle in taste.disliked_authors:
        adj -= 0.18

    if tokens and taste.positive_terms:
        pos_hits = [taste.positive_terms[t] for t in tokens if t in taste.positive_terms]
        if pos_hits:
            adj += min(0.11, (sum(pos_hits) / max(3, len(pos_hits))) * 0.14)
    if tokens and taste.negative_terms:
        neg_hits = [taste.negative_terms[t] for t in tokens if t in taste.negative_terms]
        if neg_hits:
            adj -= min(0.15, (sum(neg_hits) / max(2, len(neg_hits))) * 0.18)
    return adj


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / float(len(a | b))


def blend_feed_posts(
    posts: Sequence[ProcessedPost],
    *,
    now_dt: Optional[datetime] = None,
    taste: Optional[TasteProfile] = None,
    serendipity_every: int = 4,
) -> List[ProcessedPost]:
    """
    Blend posts across platforms, authors, domains, topics, and formats using:
      1. Per-platform percentile normalization (no single network's scale dominates)
      2. Smooth exponential freshness decay + unseen bonus
      3. Lightweight local taste affinity (saves/endorsements/follows vs hides)
      4. Greedy multi-axis MMR diversity interleaving (platform, author, domain, topic, format)
      5. Periodic serendipity slots (~25%) favoring underrepresented platforms & fresh topics
    """
    if len(posts) <= 1:
        return list(posts)

    now = now_dt or datetime.now(timezone.utc)
    manual_posts: List[ProcessedPost] = [p for p in posts if p.platform == Platform.MANUAL]
    pool_posts: List[ProcessedPost] = [p for p in posts if p.platform != Platform.MANUAL]

    if len(pool_posts) <= 1:
        return manual_posts + pool_posts

    # Precompute features per candidate
    tokens_by_id: Dict[str, Set[str]] = {}
    domain_by_id: Dict[str, str] = {}
    author_by_id: Dict[str, str] = {}
    format_by_id: Dict[str, str] = {}
    freshness_by_id: Dict[str, float] = {}
    raw_intra_score: Dict[str, float] = {}
    by_platform: Dict[str, List[ProcessedPost]] = {}

    for p in pool_posts:
        pid = p.id
        toks = _extract_tokens(p.canonical_text or p.original_text, p.topic)
        tokens_by_id[pid] = toks
        domain_by_id[pid] = _primary_domain(p)
        author_by_id[pid] = _author_key(p)
        format_by_id[pid] = _classify_format(p)
        fresh = _freshness_score(p, now)
        freshness_by_id[pid] = fresh

        eng = _real_engagement_score(p)
        cite = max(0.0, min(1.0, (p.fact_score or 0) / 100.0))
        sig = max(0.0, min(1.0, (p.signal_score or 0) / 100.0))
        # Intra-platform raw score (compared only against peers on the same platform!)
        raw_intra_score[pid] = fresh * 0.42 + cite * 0.28 + sig * 0.14 + min(1.0, eng / 5.0) * 0.16
        by_platform.setdefault(p.platform.value, []).append(p)

    # Step 1: Per-platform percentile rank (0.45 .. 1.0) with tie-aware average ranks
    # so equal-quality items never suffer arbitrary input-order gaps, and each platform's best rises equally
    base_utility: Dict[str, float] = {}
    for plat, group in by_platform.items():
        ranked = sorted(group, key=lambda x: round(raw_intra_score[x.id], 4), reverse=True)
        n = len(ranked)
        i = 0
        while i < n:
            j = i + 1
            key_i = round(raw_intra_score[ranked[i].id], 4)
            while j < n and round(raw_intra_score[ranked[j].id], 4) == key_i:
                j += 1
            avg_idx = (i + j - 1) / 2.0
            pct = 1.0 if n == 1 else (1.0 - (avg_idx / float(n - 1)))
            norm_base = 0.45 + pct * 0.55
            for k in range(i, j):
                p = ranked[k]
                fresh_component = freshness_by_id[p.id] * 0.22
                taste_adj = _taste_adjustment(p, tokens_by_id[p.id], taste)
                unseen_adj = -0.09 if int(p.view_sessions or 0) > 0 else 0.04
                base_utility[p.id] = norm_base * 0.72 + fresh_component + taste_adj + unseen_adj
            i = j

    # Step 2: Greedy multi-axis diversity & serendipity selection
    remaining: List[ProcessedPost] = list(pool_posts)
    blended: List[ProcessedPost] = []
    platform_counts: Counter = Counter()
    author_counts: Counter = Counter()
    domain_counts: Counter = Counter()
    recent_platforms: List[str] = []
    recent_authors: List[str] = []
    recent_domains: List[str] = []
    recent_formats: List[str] = []
    recent_tokens: List[Set[str]] = []

    while remaining:
        slot_index = len(blended) + 1
        is_serendipity_slot = serendipity_every > 0 and (slot_index % serendipity_every == 0)

        best_idx = 0
        best_val = -1e9
        min_plat_count = min((platform_counts[p.platform.value] for p in remaining), default=0)

        for idx, cand in enumerate(remaining):
            pid = cand.id
            plat = cand.platform.value
            auth = author_by_id[pid]
            dom = domain_by_id[pid]
            fmt = format_by_id[pid]
            toks = tokens_by_id[pid]

            score = base_utility[pid]

            # Platform diversity: prevent consecutive clumping & long-run dominance
            if recent_platforms:
                if recent_platforms[-1] == plat:
                    score -= 0.42
                elif len(recent_platforms) >= 2 and recent_platforms[-2] == plat:
                    score -= 0.18
                recent_plat_hits = sum(1 for rp in recent_platforms[-6:] if rp == plat)
                score -= recent_plat_hits * 0.065

            # Author diversity: strong spacing for same author
            if auth in recent_authors[-5:]:
                score -= 0.50
            elif author_counts[auth] > 0:
                score -= author_counts[auth] * 0.16

            # External domain diversity (e.g., multiple links to same news outlet)
            if dom and dom in recent_domains[-4:]:
                score -= 0.24
            elif dom and domain_counts[dom] >= 2:
                score -= 0.10

            # Topic / keyword diversity (MMR similarity penalty vs last 3 slots)
            max_sim = 0.0
            for prev_toks in recent_tokens[-3:]:
                sim = _jaccard(toks, prev_toks)
                if sim > max_sim:
                    max_sim = sim
            score -= max_sim * 0.38

            # Format pacing: avoid 3 identical card silhouettes in a row
            if len(recent_formats) >= 2 and recent_formats[-1] == fmt and recent_formats[-2] == fmt:
                score -= 0.09

            # Serendipity / discovery slot (~25%): boost underrepresented platforms + fresh novel topics
            if is_serendipity_slot:
                if platform_counts[plat] == min_plat_count:
                    score += 0.26
                if author_counts[auth] == 0:
                    score += 0.10
                # Reward novelty (low overlap with recent topics) + freshness
                score += (1.0 - max_sim) * 0.12 + freshness_by_id[pid] * 0.08

            if score > best_val:
                best_val = score
                best_idx = idx

        chosen = remaining.pop(best_idx)
        cid = chosen.id
        blended.append(chosen)

        c_plat = chosen.platform.value
        c_auth = author_by_id[cid]
        c_dom = domain_by_id[cid]
        c_fmt = format_by_id[cid]

        platform_counts[c_plat] += 1
        author_counts[c_auth] += 1
        if c_dom:
            domain_counts[c_dom] += 1

        recent_platforms.append(c_plat)
        recent_authors.append(c_auth)
        recent_domains.append(c_dom)
        recent_formats.append(c_fmt)
        recent_tokens.append(tokens_by_id[cid])

    return manual_posts + blended
