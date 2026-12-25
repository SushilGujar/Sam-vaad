from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional

from app.schemas import AIConfig
from app.services.translator import translate_text

_TOPIC_BEAT_MAP: Dict[str, str] = {
    "world": "World & Policy",
    "politics": "World & Policy",
    "economics": "World & Policy",
    "policy": "World & Policy",
    "tech": "Tech & Engineering",
    "engineering": "Tech & Engineering",
    "ai": "Tech & Engineering",
    "science": "Science & Space",
    "space": "Science & Space",
    "climate": "Science & Space",
    "ideas": "Ideas & Culture",
    "culture": "Ideas & Culture",
}

_BEAT_ORDER: tuple[str, ...] = (
    "World & Policy",
    "Tech & Engineering",
    "Science & Space",
    "Ideas & Culture",
    "Social & Community",
)

_URL_STRIP_RE = re.compile(r"https?://\S+", re.I)
_WS_RE = re.compile(r"\s+")


def _classify_beat(post: Dict[str, Any]) -> str:
    topic = str(post.get("topic") or "").strip().lower()
    if topic in _TOPIC_BEAT_MAP:
        return _TOPIC_BEAT_MAP[topic]
    for key, beat in _TOPIC_BEAT_MAP.items():
        if key in topic:
            return beat
    text_lower = str(post.get("translated_text") or post.get("original_text") or "").lower()
    if any(k in text_lower for k in ("climate", "nasa", "quantum", "genome", "physics", "galaxy", "orbit")):
        return "Science & Space"
    if any(k in text_lower for k in ("model", "open-source", "linux", "compiler", "chip", "benchmark", "software")):
        return "Tech & Engineering"
    if post.get("platform") == "rss":
        return "World & Policy"
    return "Social & Community"


def _distill_post_line(post: Dict[str, Any]) -> tuple[str, str]:
    raw = str(post.get("translated_text") or post.get("original_text") or post.get("canonical_text") or "").strip()
    cleaned = _URL_STRIP_RE.sub("", raw)
    cleaned = re.sub(r"\s*Article\s+URL:\s*|\s*Comments\s+URL:\s*", " ", cleaned, flags=re.I)
    parts = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    if len(parts) >= 2 and len(parts[0]) <= 165:
        headline = _WS_RE.sub(" ", parts[0])
        rest = _WS_RE.sub(" ", " ".join(parts[1:]))
        sentences = re.split(r"(?<=[.!?।。！？])\s+", rest)
        takeaway = sentences[0] if sentences and sentences[0] else rest
        return headline[:165], takeaway[:220]

    flat = _WS_RE.sub(" ", cleaned).strip()
    sentences = re.split(r"(?<=[.!?।。！？])\s+", flat)
    title = (sentences[0] if sentences else flat)[:165]
    summary = " ".join(sentences[1:2])[:220] if len(sentences) > 1 else ""
    return title, summary


async def build_signal_digest(
    posts: List[Dict[str, Any]],
    stats: Optional[Dict[str, Any]] = None,
    target_language: str = "en",
    ai_config: Optional[AIConfig] = None,
) -> Dict[str, Any]:
    """Build a structured, beat-grouped editorial signal briefing over the current feed."""
    stats = stats or {}
    if not posts:
        empty_title = "Signal Briefing"
        empty_summary = "No active posts in view yet. Pull fresh feeds or clear active filters to generate a briefing."
        if target_language and target_language != "en":
            empty_title, _, _, _ = await translate_text(empty_title, target_language=target_language, source_language="en", ai_config=ai_config)
            empty_summary, _, _, _ = await translate_text(empty_summary, target_language=target_language, source_language="en", ai_config=ai_config)
        return {
            "headline": empty_title,
            "summary": empty_summary,
            "sections": [],
            "total_stories": 0,
            "corroborated_count": 0,
            "target_language": target_language,
        }

    ranked = sorted(
        posts,
        key=lambda p: (
            float(p.get("fact_score") or 0)
            + float(p.get("duplicate_count") or 0) * 14.0
            + float(p.get("signal_score") or 0) * 0.25
        ),
        reverse=True,
    )

    by_beat: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen_titles: set[str] = set()
    corroborated_count = 0

    for p in ranked[:40]:
        if int(p.get("duplicate_count") or 0) > 0:
            corroborated_count += 1
        title, takeaway = _distill_post_line(p)
        if not title:
            continue
        norm_title = title.lower()[:90]
        if norm_title in seen_titles:
            continue
        seen_titles.add(norm_title)
        beat = _classify_beat(p)
        if len(by_beat[beat]) >= 4:
            continue
        urls = [u for u in (p.get("external_urls") or []) if isinstance(u, str) and u.startswith(("http://", "https://"))]
        article_url = urls[0] if urls else (str(p.get("url") or "") if str(p.get("url") or "").startswith(("http://", "https://")) else "")
        by_beat[beat].append({
            "post_id": str(p.get("id") or ""),
            "author": str(p.get("author") or p.get("platform") or "Source"),
            "platform": str(p.get("platform") or "rss"),
            "fact_score": int(p.get("fact_score") or 0),
            "corroborated_sources": 1 + int(p.get("duplicate_count") or 0),
            "title": title,
            "takeaway": takeaway,
            "url": article_url,
        })

    sections: List[Dict[str, Any]] = []
    for beat in _BEAT_ORDER:
        items = by_beat.get(beat)
        if items:
            sections.append({"beat": beat, "items": items})

    total_ingested = int(stats.get("total_ingested") or len(posts))
    dups = int(stats.get("duplicates_removed") or 0)
    noise = int(stats.get("noise_filtered") or 0)
    headline = "Samvad Signal Briefing"
    summary = (
        f"Distilled {len(posts)} high-signal stories from {total_ingested} items "
        f"({dups} duplicates clustered, {noise} noise posts suppressed, {corroborated_count} multi-source verified)."
    )

    if target_language and target_language != "en":
        async def _tr_en(text: str) -> str:
            out, _, did, _ = await translate_text(
                text,
                target_language=target_language,
                source_language="en",
                ai_config=ai_config,
            )
            return out if did else text

        header_task = asyncio.gather(_tr_en(headline), _tr_en(summary))
        beat_tasks = [_tr_en(sec["beat"]) for sec in sections]
        (headline, summary), *beat_labels = await asyncio.gather(header_task, *beat_tasks)
        for sec, label in zip(sections, beat_labels):
            sec["beat"] = label

    return {
        "headline": headline,
        "summary": summary,
        "sections": sections,
        "total_stories": len(posts),
        "corroborated_count": corroborated_count,
        "target_language": target_language,
    }
