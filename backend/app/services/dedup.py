from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Set, Tuple
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from app.schemas import RawPost, SuppressedItem

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "igshid",
    "igsh",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "s",
    "t",
    "feature",
}

REPOST_PREFIX_RE = re.compile(
    r"^(?:RT\s+@[\w.-]+:\s*|Reposted(?:\s+from\s+@?[\w.-]+)?[:\s-]+|"
    r"Re-?shared(?:\s+via\s+@?[\w.-]+)?[:\s-]+|Via\s+@[\w.-]+[:\s-]+|"
    r"\[(?:Repost|Cross-?post|Syndicated)\]\s*)",
    re.IGNORECASE,
)

URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
MENTION_RE = re.compile(r"(?<!\w)@[\w.-]+")
HASHTAG_TAIL_RE = re.compile(r"(?:\s+#[\w-]+)+$")
WHITESPACE_RE = re.compile(r"\s+")
NON_WORD_RE = re.compile(r"[^\w\s]", re.UNICODE)


def canonicalize_url(raw_url: str) -> str:
    """Normalize a URL by stripping tracking parameters, fragments, and trailing slashes."""
    try:
        parsed = urlparse(raw_url.strip())
        if not parsed.scheme or not parsed.netloc:
            return raw_url.strip().lower()
        netloc = parsed.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        query_items = parse_qs(parsed.query, keep_blank_values=False)
        cleaned_query = {
            k: v for k, v in query_items.items() if k.lower() not in TRACKING_PARAMS
        }
        encoded_query = urlencode(cleaned_query, doseq=True)
        path = parsed.path.rstrip("/") or "/"
        return urlunparse((parsed.scheme.lower(), netloc, path, "", encoded_query, ""))
    except Exception:
        return raw_url.strip().lower()


def extract_canonical_urls(post: RawPost) -> List[str]:
    """Extract and canonicalize URLs from external_urls and post text."""
    urls: List[str] = []
    for u in post.external_urls:
        cu = canonicalize_url(u)
        if cu and cu not in urls:
            urls.append(cu)
    for match in URL_RE.findall(post.text):
        cu = canonicalize_url(match)
        if cu and cu not in urls:
            urls.append(cu)
    return urls


def canonicalize_text(text: str) -> str:
    """Strip repost wrappers, URLs, trailing hashtags, and normalize spacing."""
    cleaned = REPOST_PREFIX_RE.sub("", text.strip()).replace("\u00a0", " ")
    # Rejoin thread/carousel counters broken across lines in DOM scraping (e.g. "1\n/\n2" -> "1/2")
    cleaned = re.sub(
        r"\s*\n+\s*(\d{1,3})\s*\n+\s*/\s*\n+\s*(\d{1,3})(?=\s*(?:\n|$))",
        r" \1/\2",
        cleaned,
    )
    cleaned = re.sub(r"\b(\d{1,3})\s*\n+\s*/\s*\n+\s*(\d{1,3})\b", r"\1/\2", cleaned)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = HASHTAG_TAIL_RE.sub("", cleaned)
    cleaned = WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def normalized_tokens(text: str) -> List[str]:
    """Tokenize text into lowercase alphanumeric/unicode tokens without mentions."""
    no_mentions = MENTION_RE.sub(" ", text)
    no_punct = NON_WORD_RE.sub(" ", no_mentions.lower())
    return [tok for tok in no_punct.split() if len(tok) > 1]


def _word_shingles(tokens: List[str], n: int = 3) -> Set[str]:
    if len(tokens) < n:
        return {" ".join(tokens)} if tokens else set()
    return {" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def _simhash64(features: List[str]) -> int:
    """Compute a 64-bit SimHash fingerprint from text features."""
    if not features:
        return 0
    weights = [0] * 64
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest, "big")
        for bit in range(64):
            if (h >> bit) & 1:
                weights[bit] += 1
            else:
                weights[bit] -= 1
    result = 0
    for bit, w in enumerate(weights):
        if w > 0:
            result |= 1 << bit
    return result


def _hamming_distance(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _parse_ts(ts: str) -> float:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


@dataclass
class DedupCluster:
    canonical_post: RawPost
    canonical_text: str
    canonical_urls: List[str]
    simhash: int
    shingles: Set[str]
    tokens: Set[str]
    suppressed_platforms: Set[str] = field(default_factory=set)
    suppressed_reasons: List[str] = field(default_factory=list)
    duplicate_count: int = 0
    member_ids: List[str] = field(default_factory=list)
    alternate_posts: List[Tuple[RawPost, str, float]] = field(default_factory=list)


def deduplicate_posts(
    posts: List[RawPost],
    jaccard_threshold: float = 0.58,
    simhash_max_bits: int = 12,
) -> Tuple[List[DedupCluster], List[SuppressedItem]]:
    """
    Extract only original content and suppress exact, repost, and near-duplicate posts.

    Sorting prioritizes:
    1. Non-repost items (`is_repost == False`, no `RT @` prefix) over reposts
    2. Earlier creation timestamp (true origin first)
    3. Richer original text / verified primary source
    """

    def _origin_rank(p: RawPost) -> Tuple[int, float, int]:
        looks_repost = p.is_repost or bool(REPOST_PREFIX_RE.match(p.text.strip()))
        ts = _parse_ts(p.created_at)
        return (1 if looks_repost else 0, ts, -len(canonicalize_text(p.text)))

    ordered = sorted(posts, key=_origin_rank)

    clusters: List[DedupCluster] = []
    suppressed: List[SuppressedItem] = []
    exact_hash_map: Dict[str, DedupCluster] = {}
    url_map: Dict[str, DedupCluster] = {}

    for post in ordered:
        canon_text = canonicalize_text(post.text)
        tokens = normalized_tokens(canon_text)
        token_set = set(tokens)
        shingles = _word_shingles(tokens, n=3)
        exact_key = hashlib.sha256(" ".join(tokens).encode("utf-8")).hexdigest()
        sh = _simhash64(list(shingles) if shingles else tokens)
        urls = extract_canonical_urls(post)

        is_explicit_repost = post.is_repost or bool(REPOST_PREFIX_RE.match(post.text.strip()))

        matched_cluster: DedupCluster | None = None
        match_reason = ""
        similarity = 0.0

        # 1. Exact canonical text match
        if tokens and exact_key in exact_hash_map:
            matched_cluster = exact_hash_map[exact_key]
            match_reason = (
                f"Repost of {matched_cluster.canonical_post.author_handle or matched_cluster.canonical_post.author}"
                if is_explicit_repost
                else f"Exact cross-platform duplicate of {matched_cluster.canonical_post.platform.value} post"
            )
            similarity = 1.0

        # 2. Shared canonical external URL + substantial token overlap
        if matched_cluster is None:
            for u in urls:
                if u in url_map:
                    candidate = url_map[u]
                    overlap = _jaccard(token_set, candidate.tokens)
                    if overlap >= 0.35 or is_explicit_repost:
                        matched_cluster = candidate
                        match_reason = (
                            f"Duplicate syndication sharing canonical URL ({u})"
                        )
                        similarity = round(max(overlap, 0.72), 2)
                        break

        # 3. Near-duplicate SimHash + shingle Jaccard similarity
        if matched_cluster is None and tokens:
            for candidate in clusters:
                shingle_sim = _jaccard(shingles, candidate.shingles)
                tok_sim = _jaccard(token_set, candidate.tokens)
                bit_dist = _hamming_distance(sh, candidate.simhash)
                if (
                    shingle_sim >= jaccard_threshold
                    or (bit_dist <= simhash_max_bits and tok_sim >= 0.55)
                ):
                    matched_cluster = candidate
                    similarity = round(max(shingle_sim, tok_sim), 2)
                    match_reason = (
                        f"Near-duplicate paraphrase ({int(similarity * 100)}% lexical overlap)"
                    )
                    break

        if matched_cluster is not None:
            matched_cluster.duplicate_count += 1
            matched_cluster.member_ids.append(post.id)
            matched_cluster.alternate_posts.append((post, match_reason, similarity))
            if post.comments:
                seen_cids = {c.id for c in matched_cluster.canonical_post.comments}
                for c in post.comments:
                    if c.id not in seen_cids:
                        seen_cids.add(c.id)
                        matched_cluster.canonical_post.comments.append(c)
            matched_cluster.suppressed_platforms.add(post.platform.value)
            if match_reason not in matched_cluster.suppressed_reasons:
                matched_cluster.suppressed_reasons.append(match_reason)
            suppressed.append(
                SuppressedItem(
                    id=post.id,
                    platform=post.platform,
                    author=post.author,
                    url=post.url,
                    text=post.text,
                    reason=match_reason,
                    category="duplicate",
                    duplicate_of_id=matched_cluster.canonical_post.id,
                    similarity_score=similarity,
                )
            )
            continue

        # Even if no earlier cluster matched, drop pure RT/repost wrappers without substantive new text
        if is_explicit_repost and len(tokens) < 5:
            suppressed.append(
                SuppressedItem(
                    id=post.id,
                    platform=post.platform,
                    author=post.author,
                    url=post.url,
                    text=post.text,
                    reason="Pure repost wrapper without original commentary",
                    category="duplicate",
                    similarity_score=1.0,
                )
            )
            continue

        cluster = DedupCluster(
            canonical_post=post,
            canonical_text=canon_text or post.text.strip(),
            canonical_urls=urls,
            simhash=sh,
            shingles=shingles,
            tokens=token_set,
            member_ids=[post.id],
        )
        clusters.append(cluster)
        if tokens:
            exact_hash_map[exact_key] = cluster
        for u in urls:
            url_map.setdefault(u, cluster)

    return clusters, suppressed
