from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from app.schemas import AIConfig, FactBreakdown, RawPost
from app.services.store import get_cached_fact_refinement, save_cached_fact_refinement

_FACT_LLM_CACHE: Dict[str, Tuple[int, str, List[str], str, bool, List[Dict[str, str]]]] = {}
_MAX_FACT_LLM_CACHE = 1500
_FACT_COOLDOWN_UNTIL: Dict[str, float] = {}
_FACT_COOLDOWN_SECONDS = 120.0

HIGH_TRUST_DOMAINS = {
    "arxiv.org",
    "nature.com",
    "science.org",
    "nih.gov",
    "pubmed.ncbi.nlm.nih.gov",
    "who.int",
    "cdc.gov",
    "nasa.gov",
    "reuters.com",
    "apnews.com",
    "bbc.com",
    "bbc.co.uk",
    "github.com",
    "ieee.org",
    "acm.org",
    "europa.eu",
    "nist.gov",
    "sec.gov",
    "federalreserve.gov",
    "openai.com",
    "deepmind.google",
    "blog.google",
    "anthropic.com",
    "w3.org",
    "esa.int",
    "home.cern",
    "bundesnetzagentur.de",
    "isro.gov.in",
}

LOW_TRUST_DOMAINS = {
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "lnkd.in",
}

STAT_CLAIM_RE = re.compile(
    r"\b\d+(?:\.\d+)?(?:\s*%|\s+(?:percent|million|billion|trillion|GW|MW|kg|km|ms|GB|TB)\b)",
    re.I,
)
YEAR_DATE_RE = re.compile(r"\b(?:19|20)\d{2}\b")
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", re.I)
SENSATIONAL_RE = re.compile(
    r"\b(?:100%\s+proven|secretly\s+confirmed|they\s+don'?t\s+want\s+you\s+to\s+know|"
    r"miracle\s+cure|doctors\s+hate|confirmed\s+hoax|share\s+before\s+deleted|"
    r"wake\s+up\s+sheeple|totally\s+debunked\s+without)\b",
    re.I,
)
HEDGING_RE = re.compile(
    r"\b(?:according\s+to|study\s+published|reported\s+by|data\s+from|preprint|"
    r"preliminary\s+findings|per\s+the\s+report|measured\s+at)\b",
    re.I,
)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+")


def _extract_claims(text: str) -> List[str]:
    sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(text.strip()) if len(s.strip()) > 12]
    claims: List[str] = []
    for sent in sentences:
        if STAT_CLAIM_RE.search(sent) or YEAR_DATE_RE.search(sent) or HEDGING_RE.search(sent):
            claims.append(sent[:220])
        elif len(claims) < 2 and len(sent.split()) >= 7:
            claims.append(sent[:220])
    return claims[:3]


def _tier_for_score(score: int, grounded: bool = False) -> str:
    if grounded:
        if score >= 80:
            return "Grounded · Supported"
        if score >= 62:
            return "Grounded · Mostly Supported"
        if score >= 42:
            return "Grounded · Mixed"
        return "Grounded · Disputed"
    if score >= 80:
        return "Well-Cited"
    if score >= 62:
        return "Cited"
    if score >= 42:
        return "Unverified"
    return "Unverified · Caution"


def _domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def score_factuality_deterministic(
    post: RawPost,
    canonical_text: str,
    canonical_urls: List[str],
    corroboration_count: int = 0,
) -> Tuple[int, str, str, List[str], FactBreakdown]:
    """
    Compute an interpretable 0-100 fact score from source reputation, primary citations,
    claim specificity, cross-source corroboration, and sensationalism penalties.
    """
    # 1. Source baseline (0-18) — popularity should not outweigh citations
    source_cred = 10
    if post.author_verified:
        source_cred += 4
    if post.author_followers >= 50_000:
        source_cred += 3
    elif post.author_followers >= 5_000:
        source_cred += 1
    if post.platform.value in {"rss", "mastodon", "bluesky"} and canonical_urls:
        source_cred += 1
    source_cred = min(18, source_cred)

    # 2. Primary citation & domain cues (0-45)
    citation_support = 6
    trusted_hits = []
    for u in canonical_urls:
        dom = _domain_of(u)
        if dom in HIGH_TRUST_DOMAINS or dom.endswith((".gov", ".edu", ".ac.uk", ".org", ".int")):
            citation_support += 22
            trusted_hits.append(dom)
        elif dom and dom not in LOW_TRUST_DOMAINS:
            citation_support += 10
    if DOI_RE.search(canonical_text):
        citation_support += 10
    if HEDGING_RE.search(canonical_text):
        citation_support += 6
    citation_support = min(45, citation_support)

    # 3. Claim specificity & verifiable detail (0-27)
    claim_specificity = 8
    if STAT_CLAIM_RE.search(canonical_text):
        claim_specificity += 10
    if YEAR_DATE_RE.search(canonical_text):
        claim_specificity += 4
    if len(canonical_text.split()) >= 18:
        claim_specificity += 5
    claim_specificity = min(27, claim_specificity)

    # 4. Cross-platform corroboration bonus (0-15)
    corroboration_bonus = min(15, corroboration_count * 5)

    # 5. Sensationalism / misinformation penalty (0-35)
    sensational_penalty = 0
    if SENSATIONAL_RE.search(post.text):
        sensational_penalty += 22
    alpha = [c for c in post.text if c.isalpha()]
    if len(alpha) >= 20 and sum(1 for c in alpha if c.isupper()) / len(alpha) > 0.5:
        sensational_penalty += 10
    if post.text.count("!") >= 4:
        sensational_penalty += 5
    if not canonical_urls and not HEDGING_RE.search(canonical_text) and STAT_CLAIM_RE.search(canonical_text):
        # Extraordinary numeric claim without any source link or attribution
        sensational_penalty += 8
    sensational_penalty = min(35, sensational_penalty)

    raw_score = (
        source_cred
        + citation_support
        + claim_specificity
        + corroboration_bonus
        - sensational_penalty
    )
    score = max(5, min(99, raw_score))
    tier = _tier_for_score(score)
    claims = _extract_claims(canonical_text)

    parts = []
    if trusted_hits:
        parts.append(f"cites {', '.join(trusted_hits[:2])}")
    elif canonical_urls:
        parts.append("links external source")
    else:
        parts.append("no primary source link")
    if corroboration_count > 0:
        parts.append(f"corroborated across {corroboration_count + 1} sources")
    if sensational_penalty >= 15:
        parts.append("sensationalist / unattributed claim pattern")

    summary = f"{tier} ({score}/100): " + "; ".join(parts) + " (citation heuristic; not live fact-checked)."
    breakdown = FactBreakdown(
        source_credibility=source_cred,
        citation_support=citation_support,
        claim_specificity=claim_specificity,
        corroboration_bonus=corroboration_bonus,
        sensationalism_penalty=sensational_penalty,
    )
    return score, tier, summary, claims, breakdown


def _parse_json_object(raw_txt: str) -> Optional[Dict[str, object]]:
    cleaned = (raw_txt or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.I | re.S).strip()
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", cleaned, flags=re.S)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None


async def refine_fact_score_with_llm(
    text: str,
    base_score: int,
    base_claims: List[str],
    ai_config: Optional[AIConfig] = None,
) -> Optional[Tuple[int, str, List[str], str, bool, List[Dict[str, str]]]]:
    """
    Optionally verify claims against live web search (Gemini Google Search grounding)
    or compute an explicitly labeled ungrounded estimate when only non-search LLMs are configured.
    Returns (score, summary, claims, engine_name, grounded, grounded_sources) or None on fallback.
    """
    gemini_key = (ai_config.gemini_api_key if ai_config else None) or os.getenv("GEMINI_API_KEY")
    xai_key = (ai_config.xai_api_key if ai_config else None) or os.getenv("XAI_API_KEY")
    openai_key = (ai_config.openai_api_key if ai_config else None) or os.getenv("OPENAI_API_KEY")
    if not (gemini_key or xai_key or openai_key):
        return None

    provider_tag = (
        f"gemini:{hashlib.sha1(gemini_key.encode('utf-8')).hexdigest()[:8]}" if gemini_key
        else f"grok:{os.getenv('GROK_MODEL', 'grok-3-mini')}:{hashlib.sha1(xai_key.encode('utf-8')).hexdigest()[:8]}" if xai_key
        else f"openai:{hashlib.sha1(openai_key.encode('utf-8')).hexdigest()[:8]}"
    )
    db_scope = os.getenv("SAMVAD_DB_PATH", "")
    persist_key = hashlib.sha256(f"{provider_tag}|{text[:1500]}".encode("utf-8")).hexdigest()
    mem_key = f"{db_scope}|{persist_key}"
    if mem_key in _FACT_LLM_CACHE:
        return _FACT_LLM_CACHE[mem_key]
    if ai_config is None:
        try:
            persisted = get_cached_fact_refinement(persist_key)
            if persisted is not None:
                _FACT_LLM_CACHE[mem_key] = persisted
                return persisted
        except Exception:
            pass

    def _store_fact_result(res_tuple: Tuple[int, str, List[str], str, bool, List[Dict[str, str]]]) -> Tuple[int, str, List[str], str, bool, List[Dict[str, str]]]:
        if len(_FACT_LLM_CACHE) >= _MAX_FACT_LLM_CACHE:
            for old_k in list(_FACT_LLM_CACHE.keys())[: _MAX_FACT_LLM_CACHE // 5]:
                _FACT_LLM_CACHE.pop(old_k, None)
        _FACT_LLM_CACHE[mem_key] = res_tuple
        if ai_config is None:
            try:
                save_cached_fact_refinement(persist_key, *res_tuple)
            except Exception:
                pass
        return res_tuple

    grounded_prompt = (
        "Use Google Search to fact-check the verifiable claims in this social post against live web sources. "
        'Reply ONLY with a valid JSON object containing: "score" (integer 0-100 reflecting how well live web evidence supports the claims), '
        '"summary" (one concise sentence <= 25 words stating what web sources support or dispute), '
        '"claims" (list of up to 3 short factual claims checked). '
        f"Citation baseline: {base_score}. Post:\n{text[:1500]}"
    )

    ungrounded_prompt = (
        "Assess the verifiability of this social post WITHOUT claiming live verification. Return strict JSON with keys: "
        '"score" (integer 0-100), "summary" (one concise sentence <= 25 words), '
        '"claims" (list of up to 3 short factual claims found). '
        f"Citation baseline: {base_score}. Post:\n{text[:1500]}"
    )

    now_mono = time.monotonic()
    if gemini_key and now_mono >= _FACT_COOLDOWN_UNTIL.get("gemini", 0.0):
        try:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-flash:generateContent?key={gemini_key}"
            )
            payload = {
                "contents": [{"parts": [{"text": grounded_prompt}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.1},
            }
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(url, json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    cand = (data.get("candidates") or [{}])[0]
                    parts = (cand.get("content") or {}).get("parts") or []
                    raw_txt = "\n".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
                    parsed = _parse_json_object(raw_txt)
                    chunks = (cand.get("groundingMetadata") or {}).get("groundingChunks") or []
                    sources: List[Dict[str, str]] = []
                    seen_urls: set[str] = set()
                    for ch in chunks:
                        web = ch.get("web") if isinstance(ch, dict) else None
                        if isinstance(web, dict):
                            u = str(web.get("uri") or "").strip()
                            title = str(web.get("title") or "").strip() or _domain_of(u) or "Source"
                            if u.startswith(("http://", "https://")) and u not in seen_urls:
                                seen_urls.add(u)
                                sources.append({"title": title[:120], "url": u})
                                if len(sources) >= 4:
                                    break
                    if parsed:
                        sc = max(0, min(100, int(parsed.get("score", base_score))))
                        is_grounded = len(sources) > 0
                        summary_raw = str(parsed.get("summary", "")).strip()
                        if is_grounded:
                            summary = summary_raw or f"Checked against {len(sources)} web source(s) ({sc}/100)."
                            engine = "gemini-2.5-flash+search"
                        else:
                            summary = f"Ungrounded AI estimate ({sc}/100): {summary_raw}" if summary_raw else f"Ungrounded AI estimate ({sc}/100)."
                            engine = "gemini-2.5-flash-ungrounded"
                        claims = [str(c) for c in (parsed.get("claims") or base_claims)[:3]]
                        return _store_fact_result((sc, summary, claims, engine, is_grounded, sources))
        except Exception:
            _FACT_COOLDOWN_UNTIL["gemini"] = time.monotonic() + _FACT_COOLDOWN_SECONDS

    if xai_key and time.monotonic() >= _FACT_COOLDOWN_UNTIL.get("grok", 0.0):
        try:
            from openai import AsyncOpenAI

            grok_model = os.getenv("GROK_MODEL", "grok-3-mini").strip() or "grok-3-mini"
            client = AsyncOpenAI(api_key=xai_key, base_url="https://api.x.ai/v1", timeout=8.0)
            resp = await client.chat.completions.create(
                model=grok_model,
                response_format={"type": "json_object"},
                temperature=0.1,
                messages=[
                    {"role": "system", "content": "You assess claim verifiability honestly without claiming live web verification. Return JSON."},
                    {"role": "user", "content": ungrounded_prompt},
                ],
            )
            parsed = json.loads(resp.choices[0].message.content or "{}")
            sc = max(0, min(100, int(parsed.get("score", base_score))))
            summary_raw = str(parsed.get("summary", "")).strip()
            summary = f"Ungrounded AI estimate ({sc}/100): {summary_raw}" if summary_raw else f"Ungrounded AI estimate ({sc}/100)."
            claims = [str(c) for c in parsed.get("claims", base_claims)[:3]]
            return _store_fact_result((sc, summary, claims, f"{grok_model}-ungrounded", False, []))
        except Exception:
            _FACT_COOLDOWN_UNTIL["grok"] = time.monotonic() + _FACT_COOLDOWN_SECONDS

    if openai_key and time.monotonic() >= _FACT_COOLDOWN_UNTIL.get("openai", 0.0):
        try:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(api_key=openai_key, timeout=8.0)
            resp = await client.chat.completions.create(
                model="gpt-4o-mini",
                response_format={"type": "json_object"},
                temperature=0.1,
                messages=[
                    {"role": "system", "content": "You assess claim verifiability honestly without claiming live web verification. Return JSON."},
                    {"role": "user", "content": ungrounded_prompt},
                ],
            )
            parsed = json.loads(resp.choices[0].message.content or "{}")
            sc = max(0, min(100, int(parsed.get("score", base_score))))
            summary_raw = str(parsed.get("summary", "")).strip()
            summary = f"Ungrounded AI estimate ({sc}/100): {summary_raw}" if summary_raw else f"Ungrounded AI estimate ({sc}/100)."
            claims = [str(c) for c in parsed.get("claims", base_claims)[:3]]
            return _store_fact_result((sc, summary, claims, "gpt-4o-mini-ungrounded", False, []))
        except Exception:
            _FACT_COOLDOWN_UNTIL["openai"] = time.monotonic() + _FACT_COOLDOWN_SECONDS

    return None


def finalize_tier(score: int, grounded: bool = False) -> str:
    return _tier_for_score(score, grounded=grounded)
