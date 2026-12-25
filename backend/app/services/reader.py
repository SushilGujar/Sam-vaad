from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.schemas import AIConfig
from app.services.translator import detect_language, translate_text

_ARTICLE_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_ARTICLE_CACHE_TTL = 600.0
_MAX_ARTICLE_CACHE = 80
_MAX_HTML_BYTES = 1_500_000
_MAX_PARAGRAPHS = 40

_READER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

_STRIP_SELECTORS = (
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "nav",
    "footer",
    "aside",
    "form",
    "button",
)


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def validate_public_http_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Ensure a URL is a public http/https destination (blocks loopback, metadata, and private IPs)."""
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("URL must start with http:// or https://")
    if parsed.username or parsed.password:
        raise ValueError("Authenticated URLs are not allowed")
    host = (parsed.hostname or "").strip().lower()
    if not host or host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Local or internal hostnames are not allowed")
    if "." not in host and ":" not in host:
        raise ValueError("Invalid public hostname")

    try:
        literal_ip = ipaddress.ip_address(host)
        if _is_disallowed_ip(literal_ip):
            raise ValueError("Private or reserved IP addresses are not allowed")
        return url
    except ValueError as exc:
        if "not allowed" in str(exc):
            raise

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"Could not resolve hostname: {host}") from exc
        if not infos:
            raise ValueError(f"Could not resolve hostname: {host}")
        for _, _, _, _, sockaddr in infos:
            resolved = sockaddr[0].split("%")[0]
            try:
                ip_obj = ipaddress.ip_address(resolved)
            except ValueError:
                continue
            if _is_disallowed_ip(ip_obj):
                raise ValueError("Destination resolves to a private or reserved network")

    return url


def _pick_meta(soup: BeautifulSoup, *attrs: Tuple[str, str]) -> str:
    for key, val in attrs:
        tag = soup.find("meta", attrs={key: val})
        if tag and tag.get("content"):
            text = re.sub(r"\s+", " ", str(tag["content"])).strip()
            if text:
                return text
    return ""


def _pick_main_container(soup: BeautifulSoup):
    candidates = []
    for selector in ("article", "main", "[role='main']", ".article-body", ".post-content", ".entry-content"):
        candidates.extend(soup.select(selector))
    if not candidates and soup.body:
        candidates = [soup.body]
    if not candidates:
        return soup

    def _score(node) -> int:
        return sum(len(p.get_text(" ", strip=True)) for p in node.find_all("p"))

    best = max(candidates, key=_score)
    return best if _score(best) >= 120 or soup.body is None else soup.body


def extract_article_from_html(html_text: str, source_url: str) -> Dict[str, Any]:
    """Extract clean article metadata and readable paragraphs from an HTML page."""
    soup = BeautifulSoup(html_text or "", "html.parser")

    title = (
        _pick_meta(soup, ("property", "og:title"), ("name", "twitter:title"))
        or (soup.find("h1").get_text(" ", strip=True) if soup.find("h1") else "")
        or (soup.title.get_text(" ", strip=True) if soup.title else "")
    )
    title = re.sub(r"\s+", " ", title).strip()[:260]

    parsed = urlparse(source_url)
    default_site = (parsed.hostname or "").lower()
    if default_site.startswith("www."):
        default_site = default_site[4:]

    site_name = _pick_meta(soup, ("property", "og:site_name")) or default_site
    byline = _pick_meta(soup, ("name", "author"), ("property", "article:author"))
    published_at = _pick_meta(soup, ("property", "article:published_time"), ("name", "pubdate"))

    raw_img = _pick_meta(soup, ("property", "og:image"), ("name", "twitter:image"))
    lead_image: Optional[str] = None
    if raw_img:
        resolved_img = urljoin(source_url, raw_img)
        if resolved_img.startswith(("http://", "https://")):
            lead_image = resolved_img

    for tag_name in _STRIP_SELECTORS:
        for bad in soup.find_all(tag_name):
            bad.decompose()

    container = _pick_main_container(soup)
    paragraphs: List[str] = []
    seen_norms: set[str] = set()
    noise_prefixes = ("subscribe", "sign up", "cookie", "all rights reserved", "read more:")

    for node in container.find_all(["p", "h2", "h3", "blockquote"]):
        txt = re.sub(r"\s+", " ", node.get_text(" ", strip=True)).strip()
        is_heading = node.name in {"h2", "h3"}
        min_len = 12 if is_heading else 36
        if len(txt) < min_len:
            continue
        lower = txt.lower()
        if lower.startswith(noise_prefixes) and len(txt) < 120:
            continue
        if title and lower == title.lower():
            continue
        norm = lower[:140]
        if norm in seen_norms:
            continue
        seen_norms.add(norm)
        paragraphs.append(txt[:1600])
        if len(paragraphs) >= _MAX_PARAGRAPHS:
            break

    if not paragraphs:
        desc = _pick_meta(soup, ("name", "description"), ("property", "og:description"))
        if desc:
            paragraphs.append(desc)

    full_text = "\n\n".join(paragraphs)
    word_count = len(full_text.split())
    reading_minutes = max(1, round(word_count / 220)) if word_count else 1

    return {
        "url": source_url,
        "title": title or site_name or "Article",
        "site_name": site_name,
        "byline": byline or None,
        "published_at": published_at or None,
        "lead_image": lead_image,
        "paragraphs": paragraphs,
        "word_count": word_count,
        "reading_minutes": reading_minutes,
    }


async def fetch_public_text_resource(url: str, *, allow_json: bool = True) -> Tuple[str, str, str]:
    """Fetch a public HTML, XML/RSS/Atom, plain-text, or JSON resource safely with redirect SSRF checks."""
    current = validate_public_http_url(url)
    allowed_tokens = ("html", "xml", "rss", "atom", "text", "json") if allow_json else ("html", "xml", "text")
    headers = {
        **_READER_HEADERS,
        "Accept": "application/rss+xml, application/atom+xml, application/feed+json, application/json, text/html, application/xml, text/xml;q=0.9, */*;q=0.8",
    }
    async with httpx.AsyncClient(timeout=8.0, headers=headers, follow_redirects=False) as client:
        for _ in range(5):
            resp = await client.get(current)
            if resp.status_code in {301, 302, 303, 307, 308}:
                loc = (resp.headers.get("location") or "").strip()
                if not loc:
                    break
                current = validate_public_http_url(urljoin(current, loc))
                continue
            if resp.status_code != 200:
                raise RuntimeError(f"Upstream returned HTTP {resp.status_code}")
            ctype = (resp.headers.get("content-type") or "").lower()
            if ctype and not any(tok in ctype for tok in allowed_tokens):
                raise ValueError("Target URL is not a readable web feed or document")
            return current, ctype, resp.text[:_MAX_HTML_BYTES]
    raise RuntimeError("Too many redirects while fetching resource")


async def _fetch_public_html(url: str) -> Tuple[str, str]:
    final_url, _, text = await fetch_public_text_resource(url, allow_json=False)
    return final_url, text


async def fetch_and_extract_article(
    url: str,
    target_language: str = "en",
    ai_config: Optional[AIConfig] = None,
) -> Dict[str, Any]:
    """Fetch an external article safely, extract clean paragraphs, and translate natively."""
    validated_url = validate_public_http_url(url)
    cache_key = (validated_url, target_language)
    now = time.monotonic()
    if ai_config is None:
        cached = _ARTICLE_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _ARTICLE_CACHE_TTL:
            return dict(cached[1])

    final_url, html_text = await _fetch_public_html(validated_url)
    extracted = extract_article_from_html(html_text, final_url)

    sample = f"{extracted['title']}\n" + "\n".join(extracted["paragraphs"][:4])
    src_lang = detect_language(sample)

    translated_title = extracted["title"]
    translated_paragraphs = list(extracted["paragraphs"])
    is_translated = False
    engine = "native-passthrough"

    if target_language and src_lang != target_language and (extracted["title"] or extracted["paragraphs"]):
        sem = asyncio.Semaphore(6)

        async def _tr(chunk: str) -> Tuple[str, bool, str]:
            if not chunk.strip():
                return chunk, False, "native-passthrough"
            async with sem:
                out, _, did_tr, eng = await translate_text(
                    chunk,
                    target_language=target_language,
                    source_language=src_lang,
                    ai_config=ai_config,
                )
                return out, did_tr, eng

        jobs = [_tr(extracted["title"])] + [_tr(p) for p in extracted["paragraphs"]]
        results = await asyncio.gather(*jobs)
        if results:
            t_title, did_t, eng_t = results[0]
            if did_t:
                translated_title = t_title
                is_translated = True
                engine = eng_t
            new_paras: List[str] = []
            for orig, (p_out, did_p, eng_p) in zip(extracted["paragraphs"], results[1:]):
                if did_p:
                    new_paras.append(p_out)
                    is_translated = True
                    if engine == "native-passthrough":
                        engine = eng_p
                else:
                    new_paras.append(orig)
            translated_paragraphs = new_paras

    payload = {
        **extracted,
        "detected_language": src_lang,
        "target_language": target_language,
        "translated_title": translated_title,
        "translated_paragraphs": translated_paragraphs,
        "is_translated": is_translated,
        "translation_engine": engine,
    }
    if ai_config is None:
        if len(_ARTICLE_CACHE) >= _MAX_ARTICLE_CACHE:
            for old_key in list(_ARTICLE_CACHE.keys())[: _MAX_ARTICLE_CACHE // 4]:
                _ARTICLE_CACHE.pop(old_key, None)
        _ARTICLE_CACHE[cache_key] = (now, payload)
    return payload
