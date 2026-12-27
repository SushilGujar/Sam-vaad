from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Tuple

from app.schemas import RawPost, Strictness

ENGAGEMENT_BAIT_PATTERNS = [
    re.compile(r"\b(?:like\s*(?:&|and)?\s*(?:rt|retweet|repost|share)|repost\s+if\s+you\s+agree)\b", re.I),
    re.compile(r"\b(?:follow\s+(?:me|for\s+(?:part\s*2|more))|comment\s+['\"]?\w+['\"]?\s+(?:below|for\s+link))\b", re.I),
    re.compile(r"\b(?:drop\s+a\s+[\w🔥❤️💯🚀👇]+|tag\s+\d+\s+friends|giveaway\s+ends)\b", re.I),
    re.compile(r"\b(?:dm\s+me\s+['\"]?\w+['\"]?|link\s+in\s+bio\s+for\s+free)\b", re.I),
]

SPAM_PROMO_PATTERNS = [
    re.compile(r"\b(?:airdrop\s+live|claim\s+your\s+\$?\w+|guaranteed\s+\d+x|100x\s+gem|presale\s+ending)\b", re.I),
    re.compile(r"\b(?:use\s+code\s+\w+\s+for\s+\d+%\s+off|sponsored\s+partner|paid\s+promotion|#ad\b|#sponsored\b)\b", re.I),
    re.compile(r"\b(?:make\s+\$\d+,?\d*\s+(?:a|per)\s+(?:day|week)|passive\s+income\s+hack)\b", re.I),
]

AI_SLOP_PATTERNS = [
    re.compile(r"(?:here'?s\s+a\s+(?:mega\s+)?thread\s*🧵|let'?s\s+dive\s+in\s*👇|you\s+won'?t\s+believe\s+#\d+)", re.I),
    re.compile(r"(?:99%\s+of\s+people\s+(?:miss|don't\s+know)\s+this|stop\s+scrolling[!.,]*\s+read\s+this)", re.I),
]

RAGE_CLICKBAIT_PATTERNS = [
    re.compile(r"\b(?:BREAKING|SHOCKING|EXPOSED|DESTROYED|OBLITERATED|BOMBSHELL)\b[!:\s]{2,}"),
    re.compile(r"(?:share\s+before\s+(?:this\s+gets?\s+)?deleted|mainstream\s+media\s+won'?t\s+show)", re.I),
]

EMOJI_ONLY_RE = re.compile(r"^[\W_0-9]+$", re.UNICODE)
HASHTAG_RE = re.compile(r"#[\w-]+")
URL_RE = re.compile(r"https?://\S+")


@dataclass
class NoiseEvaluation:
    is_noise: bool
    signal_score: int
    flags: List[str]
    reason: str


STRICTNESS_THRESHOLDS = {
    Strictness.RELAXED: 32,
    Strictness.BALANCED: 52,
    Strictness.STRICT: 68,
}


def evaluate_noise(
    post: RawPost,
    canonical_text: str,
    strictness: Strictness = Strictness.BALANCED,
) -> NoiseEvaluation:
    """
    Score signal quality (0-100) and detect noisy content:
    engagement-bait, promotional spam, AI-slop wrappers, rage-bait, and low-density posts.
    """
    score = 88
    flags: List[str] = []
    reasons: List[str] = []

    raw = post.text.strip()
    clean_no_url = URL_RE.sub("", canonical_text).strip()
    hashtag_count = len(HASHTAG_RE.findall(raw))
    clean_no_tags = HASHTAG_RE.sub("", clean_no_url).strip()
    words = re.findall(r"\b\w+\b", clean_no_tags)
    has_media = (post.media_type and str(post.media_type).lower() != "text") or bool(
        (post.metadata or {}).get("media")
    )

    if not has_media and (not clean_no_tags or EMOJI_ONLY_RE.match(clean_no_tags) or len(words) < 5):
        score -= 55
        flags.append("low_information_density")
        reasons.append("Too brief or lacks substantive informational content")

    if hashtag_count >= 4:
        penalty = min(36, (hashtag_count - 2) * 6)
        if hashtag_count >= len(words):
            penalty += 18
        score -= penalty
        flags.append("hashtag_stuffing")
        reasons.append(f"Excessive hashtag stuffing ({hashtag_count} tags)")

    for pat in ENGAGEMENT_BAIT_PATTERNS:
        if pat.search(raw):
            score -= 36
            flags.append("engagement_bait")
            reasons.append("Contains engagement-farming CTA")
            break

    for pat in SPAM_PROMO_PATTERNS:
        if pat.search(raw):
            score -= 48
            flags.append("promo_spam")
            reasons.append("Contains promotional, affiliate, or crypto spam signals")
            break

    for pat in AI_SLOP_PATTERNS:
        if pat.search(raw):
            score -= 26
            flags.append("slop_template")
            reasons.append("Uses viral thread-bait / AI-slop framing")
            break

    for pat in RAGE_CLICKBAIT_PATTERNS:
        if pat.search(raw):
            score -= 24
            flags.append("rage_clickbait")
            reasons.append("Sensationalist / viral panic formatting")
            break

    # Excessive ALL-CAPS ratio
    alpha_chars = [c for c in clean_no_url if c.isalpha()]
    if len(alpha_chars) >= 20:
        upper_ratio = sum(1 for c in alpha_chars if c.isupper()) / len(alpha_chars)
        if upper_ratio > 0.55:
            score -= 20
            flags.append("excessive_caps")
            reasons.append("Shouting / excessive uppercase formatting")

    # Excessive exclamation / question spam
    if raw.count("!") >= 4 or "???" in raw or "!!!" in raw:
        score -= 12
        flags.append("punctuation_spam")
        reasons.append("Excessive exclamation/punctuation")

    # Positive boosts for genuine original reporting / primary links / substance
    if len(words) >= 18:
        score += 8
    if post.external_urls or URL_RE.search(raw):
        score += 5
    if post.author_verified:
        score += 4

    bounded_score = max(0, min(100, score))
    threshold = STRICTNESS_THRESHOLDS[strictness]
    is_noise = bounded_score < threshold

    summary_reason = "; ".join(reasons) if reasons else "Passed signal quality threshold"
    return NoiseEvaluation(
        is_noise=is_noise,
        signal_score=bounded_score,
        flags=flags,
        reason=summary_reason,
    )
