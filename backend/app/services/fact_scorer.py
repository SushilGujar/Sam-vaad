from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx

from app.schemas import AIConfig, FactBreakdown, RawPost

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


def _tier_for_score(score: int) -> str:
    if score >= 80:
        return "Verified High"
    if score >= 62:
        return "Mostly Factual"
    if score >= 42:
        return "Mixed / Unverified"
    return "Low Credibility"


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
    # 1. Source credibility (0-30)
    source_cred = 14
    if post.author_verified:
        source_cred += 7
    if post.author_followers >= 50_000:
        source_cred += 5
    elif post.author_followers >= 5_000:
        source_cred += 3
    if post.platform.value in {"rss", "mastodon", "bluesky"} and canonical_urls:
        source_cred += 2
    source_cred = min(30, source_cred)

    # 2. Primary citation & domain verification (0-30)
    citation_support = 6
    trusted_hits = []
    for u in canonical_urls:
        dom = _domain_of(u)
        if dom in HIGH_TRUST_DOMAINS or dom.endswith((".gov", ".edu", ".ac.uk", ".org", ".int")):
            citation_support += 14
            trusted_hits.append(dom)
        elif dom and dom not in LOW_TRUST_DOMAINS:
            citation_support += 6
    if DOI_RE.search(canonical_text):
        citation_support += 10
    if HEDGING_RE.search(canonical_text):
        citation_support += 6
    citation_support = min(30, citation_support)

    # 3. Claim specificity & verifiable detail (0-25)
    claim_specificity = 8
    if STAT_CLAIM_RE.search(canonical_text):
        claim_specificity += 9
    if YEAR_DATE_RE.search(canonical_text):
        claim_specificity += 4
    if len(canonical_text.split()) >= 20:
        claim_specificity += 4
    claim_specificity = min(25, claim_specificity)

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

    summary = f"{tier} ({score}/100): " + "; ".join(parts) + "."
    breakdown = FactBreakdown(
        source_credibility=source_cred,
        citation_support=citation_support,
        claim_specificity=claim_specificity,
        corroboration_bonus=corroboration_bonus,
        sensationalism_penalty=sensational_penalty,
    )
    return score, tier, summary, claims, breakdown


async def refine_fact_score_with_llm(
    text: str,
    base_score: int,
    base_claims: List[str],
    ai_config: Optional[AIConfig] = None,
) -> Optional[Tuple[int, str, List[str], str]]:
    """
    Optionally refine fact score and explanation using Gemini, Grok (xAI), or OpenAI when API keys exist.
    Returns (score, summary, claims, engine_name) or None on fallback.
    """
    gemini_key = (ai_config.gemini_api_key if ai_config else None) or os.getenv("GEMINI_API_KEY")
    xai_key = (ai_config.xai_api_key if ai_config else None) or os.getenv("XAI_API_KEY")
    openai_key = (ai_config.openai_api_key if ai_config else None) or os.getenv("OPENAI_API_KEY")

    prompt = (
        "Assess the factual verifiability of this social post. Return strict JSON with keys: "
        '"score" (integer 0-100), "summary" (one concise sentence <= 25 words), '
        '"claims" (list of up to 3 short factual claims found). '
        f"Heuristic baseline score: {base_score}. Post:\n{text[:1500]}"
    )

    if gemini_key:
        try:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-flash:generateContent?key={gemini_key}"
            )
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
            }
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(url, json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    raw_txt = data["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = json.loads(raw_txt)
                    sc = max(0, min(100, int(parsed.get("score", base_score))))
                    summary = str(parsed.get("summary", "")) or f"AI-verified ({sc}/100)."
                    claims = [str(c) for c in parsed.get("claims", base_claims)[:3]]
                    return sc, summary, claims, "gemini-2.5-flash"
        except Exception:
            pass

    if xai_key:
        try:
            from openai import AsyncOpenAI

            grok_model = os.getenv("GROK_MODEL", "grok-2").strip() or "grok-2"
            client = AsyncOpenAI(api_key=xai_key, base_url="https://api.x.ai/v1", timeout=8.0)
            resp = await client.chat.completions.create(
                model=grok_model,
                response_format={"type": "json_object"},
                temperature=0.1,
                messages=[
                    {"role": "system", "content": "You are a strict fact-checking assistant returning JSON."},
                    {"role": "user", "content": prompt},
                ],
            )
            parsed = json.loads(resp.choices[0].message.content or "{}")
            sc = max(0, min(100, int(parsed.get("score", base_score))))
            summary = str(parsed.get("summary", "")) or f"AI-verified ({sc}/100)."
            claims = [str(c) for c in parsed.get("claims", base_claims)[:3]]
            return sc, summary, claims, grok_model
        except Exception:
            pass

    if openai_key:
        try:
            from openai import AsyncOpenAI

            client = AsyncOpenAI(api_key=openai_key, timeout=8.0)
            resp = await client.chat.completions.create(
                model="gpt-4o-mini",
                response_format={"type": "json_object"},
                temperature=0.1,
                messages=[
                    {"role": "system", "content": "You are a strict fact-checking assistant returning JSON."},
                    {"role": "user", "content": prompt},
                ],
            )
            parsed = json.loads(resp.choices[0].message.content or "{}")
            sc = max(0, min(100, int(parsed.get("score", base_score))))
            summary = str(parsed.get("summary", "")) or f"AI-verified ({sc}/100)."
            claims = [str(c) for c in parsed.get("claims", base_claims)[:3]]
            return sc, summary, claims, "gpt-4o-mini"
        except Exception:
            pass

    return None


def finalize_tier(score: int) -> str:
    return _tier_for_score(score)
