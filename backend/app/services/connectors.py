from __future__ import annotations

import asyncio
import hashlib
import html
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from app.schemas import AIConfig, Platform, PostComment, RawPost
from app.services.oauth import ensure_fresh_access_token, get_access_token, get_token_record
from app.services.store import DEFAULT_USER_ID

URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.I)


def get_curated_demo_posts() -> List[RawPost]:
    """
    Realistic multi-platform, multilingual dataset demonstrating:
    - Original posts across Threads, Instagram, Facebook, X, Bluesky, Mastodon, Reddit
    - Exact reposts, tracking-URL syndications, and near-duplicate paraphrases
    - Engagement-bait, crypto spam, and AI-slop threads
    - High-credibility primary citations vs unverified viral claims
    - Non-English original posts (es, fr, de, ja, zh-CN, hi) for native translation
    """
    return [
        # --- Cluster 1: Original research + cross-platform duplicates ---
        RawPost(
            id="th-101",
            platform=Platform.THREADS,
            author="Dr. Elena Vance",
            author_handle="@evance_climate",
            author_followers=64200,
            author_verified=True,
            text=(
                "Nuevo informe del Observatorio Europeo del Clima: la generación solar superó el 28.4% "
                "de la demanda eléctrica regional durante el segundo trimestre de 2026. "
                "Datos auditados y abiertos disponibles en https://europa.eu/energy/q2-2026-solar"
            ),
            url="https://www.threads.net/@evance_climate/post/th101",
            created_at="2026-12-04T09:10:00Z",
            language="es",
            external_urls=["https://europa.eu/energy/q2-2026-solar"],
            media_type="image",
            metadata={"media": [{"type": "image", "url": "https://images.unsplash.com/photo-1509395176047-4a66953fd231?auto=format&fit=crop&w=1200&q=82", "alt": "Solar panels generating renewable energy"}]},
            likes=1420,
            reposts=312,
            replies=84,
        ),
        RawPost(
            id="x-102",
            platform=Platform.X,
            author="Daily Green Wire",
            author_handle="@dailygreenwire",
            author_followers=18000,
            text=(
                "RT @evance_climate: Nuevo informe del Observatorio Europeo del Clima: la generación solar superó el 28.4% "
                "de la demanda eléctrica regional durante el segundo trimestre de 2026. "
                "https://europa.eu/energy/q2-2026-solar?utm_source=twitter&utm_campaign=syndicate"
            ),
            url="https://x.com/dailygreenwire/status/102",
            created_at="2026-12-04T09:35:00Z",
            language="es",
            is_repost=True,
            reposted_from="@evance_climate",
            external_urls=["https://europa.eu/energy/q2-2026-solar?utm_source=twitter&utm_campaign=syndicate"],
            likes=210,
            reposts=44,
        ),
        RawPost(
            id="fb-103",
            platform=Platform.FACEBOOK,
            author="Solar News Hub",
            author_handle="SolarNewsHub",
            author_followers=9200,
            text=(
                "Reposted from @evance_climate - Nuevo informe del Observatorio Europeo del Clima: "
                "la generación solar superó el 28.4% de la demanda eléctrica regional durante el segundo trimestre de 2026. "
                "https://europa.eu/energy/q2-2026-solar?fbclid=IwAR12345"
            ),
            url="https://www.facebook.com/SolarNewsHub/posts/103",
            created_at="2026-12-04T10:02:00Z",
            language="es",
            is_repost=True,
            external_urls=["https://europa.eu/energy/q2-2026-solar?fbclid=IwAR12345"],
            likes=95,
            reposts=19,
        ),
        # --- Cluster 2: French ESA telemetry + independent Bluesky corroboration ---
        RawPost(
            id="ms-201",
            platform=Platform.MASTODON,
            author="Observatoire Spatial",
            author_handle="@obs_spatial@mastodon.social",
            author_followers=41500,
            author_verified=True,
            text=(
                "L'Agence spatiale européenne publie les premières mesures calibrées du télescope Euclid, "
                "montrant une cartographie détaillée de 14 millions de galaxies lointaines. "
                "Données publiques: https://www.esa.int/Science_Exploration/Space_Science/Euclid"
            ),
            url="https://mastodon.social/@obs_spatial/201",
            created_at="2026-12-04T10:15:00Z",
            language="fr",
            external_urls=["https://www.esa.int/Science_Exploration/Space_Science/Euclid"],
            likes=890,
            reposts=245,
            replies=42,
        ),
        RawPost(
            id="bs-202",
            platform=Platform.BLUESKY,
            author="Astrophysics Digest",
            author_handle="@astrodigest.bsky.social",
            author_followers=27800,
            author_verified=True,
            text=(
                "Independent verification from the Euclid Consortium archive confirms calibrated wide-field "
                "spectroscopy covering 14 million distant galaxies with sub-arcsecond alignment. "
                "Archive DOI 10.5270/esa-euclid-2026 at https://www.esa.int/Science_Exploration/Space_Science/Euclid"
            ),
            url="https://bsky.app/profile/astrodigest.bsky.social/post/202",
            created_at="2026-12-04T11:05:00Z",
            language="en",
            external_urls=["https://www.esa.int/Science_Exploration/Space_Science/Euclid"],
            likes=640,
            reposts=170,
            replies=31,
        ),
        # --- Cluster 3: Japanese NII research + Reddit near-duplicate paraphrase ---
        RawPost(
            id="bs-301",
            platform=Platform.BLUESKY,
            author="Kenji Takahashi",
            author_handle="@ktakahashi.bsky.social",
            author_followers=19400,
            author_verified=True,
            text=(
                "国立情報学研究所の最新研究によると、新しいオープンソースの圧縮アルゴリズムにより、"
                "データ転送帯域幅が42.5%削減されました。論文とベンチマークを公開: https://arxiv.org/abs/2612.01492"
            ),
            url="https://bsky.app/profile/ktakahashi.bsky.social/post/301",
            created_at="2026-12-04T08:40:00Z",
            language="ja",
            external_urls=["https://arxiv.org/abs/2612.01492"],
            likes=530,
            reposts=140,
            replies=29,
        ),
        RawPost(
            id="rd-302",
            platform=Platform.REDDIT,
            author="u/net_systems",
            author_handle="u/net_systems",
            author_followers=3200,
            text=(
                "National Institute of Informatics open-source compression benchmark achieves 42.5% bandwidth reduction "
                "in distributed telemetry tests without increasing CPU tail latency. Paper: https://arxiv.org/abs/2612.01492?ref=reddit"
            ),
            url="https://www.reddit.com/r/compsci/comments/302",
            created_at="2026-12-04T11:20:00Z",
            language="en",
            external_urls=["https://arxiv.org/abs/2612.01492?ref=reddit"],
            likes=412,
            reposts=38,
            replies=67,
        ),
        # --- Cluster 4: Chinese battery benchmark (original) ---
        RawPost(
            id="ig-401",
            platform=Platform.INSTAGRAM,
            author="Materials Lab Weekly",
            author_handle="@materialslab.weekly",
            author_followers=33000,
            author_verified=True,
            text=(
                "根据最新发布的开源基准测试，新型电池电解液配方在 1200 次循环后仍保持 94.2% 以上的容量。"
                "完整实验数据已在 https://github.com/open-battery-bench/2026-electrolyte 公开"
            ),
            url="https://www.instagram.com/p/ig401/",
            created_at="2026-12-04T12:00:00Z",
            language="zh-CN",
            external_urls=["https://github.com/open-battery-bench/2026-electrolyte"],
            media_type="image",
            metadata={"media": [{"type": "image", "url": "https://images.unsplash.com/photo-1593941707882-a5bba14938c7?auto=format&fit=crop&w=1200&q=82", "alt": "Battery research and laboratory equipment"}]},
            likes=760,
            reposts=88,
            replies=24,
        ),
        # --- Cluster 5: German industrial emissions report + exact duplicate ---
        RawPost(
            id="ms-501",
            platform=Platform.MASTODON,
            author="UmweltDaten DE",
            author_handle="@umweltdaten@mastodon.social",
            author_followers=14200,
            text=(
                "Neue Messdaten der Bundesnetzagentur zeigen einen Rückgang der Industrieemissionen um 11.8% "
                "im Jahresvergleich 2026. Vollständiger Datensatz: https://www.bundesnetzagentur.de/data-2026"
            ),
            url="https://mastodon.social/@umweltdaten/501",
            created_at="2026-12-04T12:15:00Z",
            language="de",
            external_urls=["https://www.bundesnetzagentur.de/data-2026"],
            likes=340,
            reposts=92,
            replies=19,
        ),
        RawPost(
            id="th-502",
            platform=Platform.THREADS,
            author="EU Eco Mirror",
            author_handle="@euecomirror",
            author_followers=2100,
            text=(
                "Neue Messdaten der Bundesnetzagentur zeigen einen Rückgang der Industrieemissionen um 11.8% "
                "im Jahresvergleich 2026. Vollständiger Datensatz: https://www.bundesnetzagentur.de/data-2026?igshid=abc999"
            ),
            url="https://www.threads.net/@euecomirror/post/th502",
            created_at="2026-12-04T12:40:00Z",
            language="de",
            external_urls=["https://www.bundesnetzagentur.de/data-2026?igshid=abc999"],
            likes=41,
            reposts=8,
        ),
        # --- Cluster 6: Hindi ISRO announcement (original) ---
        RawPost(
            id="x-601",
            platform=Platform.X,
            author="Vigyan Samachar",
            author_handle="@vigyansamachar",
            author_followers=88000,
            author_verified=True,
            text=(
                "भारतीय अंतरिक्ष अनुसंधान संगठन ने घोषणा की है कि नया पृथ्वी अवलोकन उपग्रह "
                "सफलतापूर्वक कक्षा में स्थापित हो गया है। आधिकारिक रिपोर्ट: https://www.isro.gov.in/eos-2026-mission"
            ),
            url="https://x.com/vigyansamachar/status/601",
            created_at="2026-12-04T13:00:00Z",
            language="hi",
            external_urls=["https://www.isro.gov.in/eos-2026-mission"],
            likes=2310,
            reposts=510,
            replies=112,
        ),
        # --- Cluster 7: Unverified sensational rumor (kept by noise filter if substantive, flagged low fact score!) ---
        RawPost(
            id="fb-701",
            platform=Platform.FACEBOOK,
            author="Insider Alerts Network",
            author_handle="InsiderAlertsNet",
            author_followers=4100,
            text=(
                "100% PROVEN: Secretly confirmed internal memo reveals every smartphone battery loses 60% capacity "
                "after midnight updates and they don't want you to know. Share before deleted."
            ),
            url="https://www.facebook.com/InsiderAlertsNet/posts/701",
            created_at="2026-12-04T13:15:00Z",
            language="en",
            likes=180,
            reposts=95,
        ),
        # --- Noise / Spam / Engagement-Bait items (filtered out by noise filter) ---
        RawPost(
            id="x-801",
            platform=Platform.X,
            author="GrowthGuruAI",
            author_handle="@growthguru_ai",
            author_followers=12400,
            text=(
                "99% of people miss this! Here's a mega thread 🧵 Let's dive in 👇 "
                "Like & RT if you agree and comment 'GUIDE' below for free access! #AI #Productivity #Tech #Growth #Hacks #Viral"
            ),
            url="https://x.com/growthguru_ai/status/801",
            created_at="2026-12-04T13:20:00Z",
            language="en",
            likes=320,
            reposts=80,
        ),
        RawPost(
            id="ig-802",
            platform=Platform.INSTAGRAM,
            author="AlphaCoin Drops",
            author_handle="@alphacoindrops",
            author_followers=900,
            text=(
                "AIRDROP LIVE 🚀🔥 Claim your $NOVA 100x gem before presale ending! "
                "DM me 'CLAIM' or link in bio for free passive income hack!! #crypto #airdrop #100x #gem #web3 #promo"
            ),
            url="https://www.instagram.com/p/ig802/",
            created_at="2026-12-04T13:25:00Z",
            language="en",
            likes=14,
            reposts=2,
        ),
        RawPost(
            id="th-803",
            platform=Platform.THREADS,
            author="Daily Vibe",
            author_handle="@dailyvibe",
            author_followers=600,
            text="🔥🔥💯👇👇👇",
            url="https://www.threads.net/@dailyvibe/post/803",
            created_at="2026-12-04T13:30:00Z",
            language="en",
            likes=11,
        ),
    ]


def _extract_bsky_facet_urls(record: Dict[str, Any]) -> List[str]:
    urls: List[str] = []
    for facet in record.get("facets") or []:
        for feat in facet.get("features") or []:
            uri = feat.get("uri")
            if uri and isinstance(uri, str) and uri not in urls:
                urls.append(uri)
    return urls


def _clean_external_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw or not raw.startswith(("http://", "https://")):
        return ""
    try:
        from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
        parts = urlsplit(raw)
        if not parts.netloc or "." not in parts.netloc or parts.netloc.endswith("."):
            return ""
        drop_prefixes = ("utm_", "fbclid", "igshid", "mc_", "gclid", "ref")
        kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if not k.lower().startswith(drop_prefixes)]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))
    except Exception:
        return ""


def _url_domain(url: str) -> str:
    try:
        from urllib.parse import urlsplit
        host = (urlsplit(url).netloc or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _clean_mastodon_html(raw_html: str) -> Tuple[str, List[str]]:
    soup = BeautifulSoup(raw_html or "", "html.parser")
    ext_urls: List[str] = []

    for a in list(soup.find_all("a", href=True)):
        href = str(a.get("href") or "").strip()
        classes = set(a.get("class") or [])
        is_tag = "/tags/" in href or "hashtag" in classes
        is_mention = "mention" in classes or a.get_text("", strip=True).startswith("@")
        if href.startswith(("http://", "https://")) and not is_tag and not is_mention:
            cleaned = _clean_external_url(href)
            if cleaned and cleaned not in ext_urls:
                ext_urls.append(cleaned)
            # Remove fragmented URL anchor text (e.g. Flipboard/Mastodon invisible spans) from prose
            a.decompose()

    for br in soup.find_all("br"):
        br.replace_with("\n")

    paragraphs: List[str] = []
    p_tags = soup.find_all("p")
    if p_tags:
        for p in p_tags:
            chunk = p.get_text("", strip=False)
            chunk = re.sub(r"[ \t]+", " ", chunk).strip()
            if chunk:
                paragraphs.append(chunk)
        text = "\n\n".join(paragraphs)
    else:
        text = re.sub(r"[ \t]+", " ", soup.get_text("", strip=False)).strip()

    # Strip Flipboard/ActivityPub syndication footers like "Posted into Politics @politics-BBCNews"
    text = re.sub(r"(?:\n+|\s+)Posted\s+into\s+[^\n@]{1,80}@\s*[\w.-]+(?:@[\w.-]+)?\s*$", "", text, flags=re.I)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text, ext_urls


def _extract_bsky_media(embed: Dict[str, Any]) -> List[Dict[str, Any]]:
    media: List[Dict[str, Any]] = []
    images = embed.get("images") or (embed.get("media") or {}).get("images") or []
    for image in images:
        u = image.get("fullsize") or image.get("thumb") or ""
        if u:
            media.append({
                "type": "image",
                "url": u,
                "thumbnail": image.get("thumb"),
                "alt": image.get("alt") or "",
            })
    video_embed = (
        embed
        if embed.get("playlist")
        else (
            embed.get("media")
            if isinstance(embed.get("media"), dict) and (embed.get("media") or {}).get("playlist")
            else None
        )
    )
    if isinstance(video_embed, dict) and video_embed.get("playlist"):
        media.append({
            "type": "video",
            "url": str(video_embed["playlist"]),
            "thumbnail": video_embed.get("thumbnail") or "",
            "alt": video_embed.get("alt") or "Bluesky video",
        })
    ext = embed.get("external") or (embed.get("media") or {}).get("external") or {}
    ext_uri = _clean_external_url(ext.get("uri") or "")
    if ext_uri:
        media.append({
            "type": "link",
            "url": ext_uri,
            "title": (ext.get("title") or "").strip(),
            "description": (ext.get("description") or "").strip(),
            "thumbnail": ext.get("thumb") or "",
            "domain": _url_domain(ext_uri),
        })
    return media


def _bsky_extract_quoted_view(embed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(embed, dict):
        return None
    rec_embed = embed.get("record")
    if not isinstance(rec_embed, dict):
        return None
    q_view = rec_embed.get("record") if isinstance(rec_embed.get("record"), dict) else rec_embed
    if not isinstance(q_view, dict):
        return None
    q_val = q_view.get("value") or q_view.get("record") or {}
    q_txt = (q_val.get("text") or "").strip() if isinstance(q_val, dict) else ""
    if not q_txt or not q_view.get("uri"):
        return None
    return q_view


def _bsky_raw_post_from_quote(q_view: Dict[str, Any]) -> Optional[RawPost]:
    q_record = q_view.get("value") or q_view.get("record") or {}
    q_embeds = q_view.get("embeds") or []
    first_embed = q_embeds[0] if q_embeds and isinstance(q_embeds[0], dict) else {}
    adapted = {
        "uri": q_view.get("uri", ""),
        "author": q_view.get("author") or {},
        "record": q_record,
        "embed": first_embed,
        "likeCount": q_view.get("likeCount", 0),
        "repostCount": q_view.get("repostCount", 0),
        "replyCount": q_view.get("replyCount", 0),
    }
    return _bsky_raw_post(adapted)


def _bsky_raw_post(item: Dict[str, Any], *, reason: Optional[Dict[str, Any]] = None) -> Optional[RawPost]:
    record = item.get("record") or {}
    author = item.get("author") or {}
    text = (record.get("text") or "").strip()
    if not text:
        return None
    is_repost = (reason or {}).get("$type") == "app.bsky.feed.defs#reasonRepost"
    embed = item.get("embed") or {}
    bsky_media = _extract_bsky_media(embed)
    ext_urls = _extract_bsky_facet_urls(record)
    ext_card = (embed.get("external") or {}).get("uri")
    if ext_card and ext_card not in ext_urls:
        ext_urls.append(ext_card)
    for u in URL_RE.findall(text):
        if u not in ext_urls:
            ext_urls.append(u)

    handle = author.get("handle", "bsky.user")
    uri = item.get("uri", "")
    rkey = uri.split("/")[-1] if uri else uuid.uuid4().hex[:8]

    quoted_text: Optional[str] = None
    rec_embed = embed.get("record") or {}
    if isinstance(rec_embed, dict):
        q_view = rec_embed.get("record") if isinstance(rec_embed.get("record"), dict) else rec_embed
        if isinstance(q_view, dict):
            q_val = q_view.get("value") or q_view.get("record") or {}
            q_txt = (q_val.get("text") or "").strip() if isinstance(q_val, dict) else ""
            q_author = (q_view.get("author") or {}).get("handle") or ""
            if q_txt:
                quoted_text = f"@{q_author}: {q_txt}" if q_author else q_txt

    bsky_media_type = (
        bsky_media[0]["type"]
        if len(bsky_media) == 1
        else ("mixed" if bsky_media else "text")
    )
    return RawPost(
        id=f"bsky-{rkey}",
        platform=Platform.BLUESKY,
        author=author.get("displayName") or handle,
        author_handle=f"@{handle}",
        url=f"https://bsky.app/profile/{handle}/post/{rkey}",
        created_at=record.get("createdAt") or datetime.now(timezone.utc).isoformat(),
        text=text,
        is_repost=is_repost,
        quoted_text=quoted_text,
        external_urls=ext_urls,
        media_type=bsky_media_type,
        metadata={"media": bsky_media} if bsky_media else {},
        likes=int(item.get("likeCount", 0) or 0),
        reposts=int(item.get("repostCount", 0) or 0),
        replies=int(item.get("replyCount", 0) or 0),
    )


def _bsky_comment(item: Dict[str, Any]) -> Optional[PostComment]:
    record = item.get("record") or {}
    author = item.get("author") or {}
    text = (record.get("text") or "").strip()
    if not text:
        return None
    handle = author.get("handle", "bsky.user")
    uri = item.get("uri", "")
    rkey = uri.split("/")[-1] if uri else uuid.uuid4().hex[:8]
    return PostComment(
        id=f"bsky-{rkey}",
        author=author.get("displayName") or handle,
        author_handle=f"@{handle}",
        text=text,
        url=f"https://bsky.app/profile/{handle}/post/{rkey}",
        created_at=record.get("createdAt") or datetime.now(timezone.utc).isoformat(),
        likes=int(item.get("likeCount", 0) or 0),
    )


def _append_comment_unique(post: RawPost, comment: Optional[PostComment]) -> None:
    if not comment or comment.id == post.id:
        return
    if any(c.id == comment.id for c in post.comments):
        return
    post.comments.append(comment)


BLUESKY_DISCOVERY_QUERIES: List[str] = [
    "science OR space",
    "design OR architecture",
    "economy OR policy",
    "history OR books",
    "climate OR energy",
    "engineering OR software",
]
MASTODON_DISCOVERY_TAGS: List[str] = [
    "science",
    "technology",
    "worldnews",
    "design",
    "photography",
    "climate",
    "economics",
    "books",
]
CURATED_RSS_BEATS: List[List[Tuple[str, str, str]]] = [
    # Tech & Engineering
    [
        ("https://hnrss.org/frontpage", "Hacker News", "Tech"),
        ("https://techcrunch.com/feed/", "TechCrunch", "Tech"),
        ("https://feeds.arstechnica.com/arstechnica/index", "Ars Technica", "Tech"),
        ("https://www.theverge.com/rss/index.xml", "The Verge", "Tech"),
        ("https://www.wired.com/feed/rss", "Wired", "Tech"),
    ],
    # Science & Space
    [
        ("https://www.quantamagazine.org/feed/", "Quanta Magazine", "Science"),
        ("https://www.nasa.gov/rss/dyn/breaking_news.rss", "NASA", "Space"),
        ("https://www.sciencedaily.com/rss/all.xml", "ScienceDaily", "Science"),
        ("https://spectrum.ieee.org/feeds/feed.rss", "IEEE Spectrum", "Engineering"),
        ("https://www.technologyreview.com/feed/", "MIT Technology Review", "Science"),
    ],
    # World & Policy
    [
        ("https://feeds.bbci.co.uk/news/world/rss.xml", "BBC World", "World"),
        ("https://rss.nytimes.com/services/xml/rss/nyt/World.xml", "The New York Times", "World"),
        ("https://www.theguardian.com/world/rss", "The Guardian", "World"),
        ("https://www.aljazeera.com/xml/rss/all.xml", "Al Jazeera", "World"),
        ("https://feeds.npr.org/1001/rss.xml", "NPR", "World"),
    ],
    # Ideas, Markets & Developer Community
    [
        ("https://rss.dw.com/xml/rss-en-all", "Deutsche Welle", "World"),
        ("https://www.economist.com/international/rss.xml", "The Economist", "Economics"),
        ("https://aeon.co/feed.rss", "Aeon", "Ideas"),
        ("https://lobste.rs/rss", "Lobsters", "Engineering"),
        ("https://dev.to/feed", "DEV Community", "Engineering"),
    ],
]

_RSS_SITE_CACHE: Dict[str, Tuple[float, List[RawPost]]] = {}
_RSS_CACHE_TTL_SECONDS = 180.0


def get_global_content_sites() -> List[Dict[str, str]]:
    """Return all curated global content feeds available for live ingestion."""
    sites: List[Dict[str, str]] = []
    seen_urls: set[str] = set()
    for beat_feeds in CURATED_RSS_BEATS:
        for url, label, topic in beat_feeds:
            if url in seen_urls:
                continue
            seen_urls.add(url)
            sites.append({"url": url, "name": label, "topic": topic})
    return sites
_DISCOVERY_ROTATION_IDX = 0


def _next_rotation_step() -> int:
    global _DISCOVERY_ROTATION_IDX
    step = _DISCOVERY_ROTATION_IDX
    _DISCOVERY_ROTATION_IDX += 1
    return step


def _select_rotating_rss_feeds() -> List[Tuple[str, str, str]]:
    step = _next_rotation_step()
    selected: List[Tuple[str, str, str]] = []
    for beat_idx, beat_feeds in enumerate(CURATED_RSS_BEATS):
        selected.append(beat_feeds[(step + beat_idx) % len(beat_feeds)])
    return selected


def _infer_rss_meta(feed_url: str) -> Tuple[str, Optional[str]]:
    for beat_feeds in CURATED_RSS_BEATS:
        for url, label, topic in beat_feeds:
            if url == feed_url:
                return label, topic
    domain_map = (
        ("arxiv.org", ("arXiv", "Science")),
        ("hnrss.org", ("Hacker News", "Tech")),
        ("techcrunch.com", ("TechCrunch", "Tech")),
        ("arstechnica.com", ("Ars Technica", "Tech")),
        ("theverge.com", ("The Verge", "Tech")),
        ("wired.com", ("Wired", "Tech")),
        ("quantamagazine", ("Quanta Magazine", "Science")),
        ("nasa.gov", ("NASA", "Space")),
        ("sciencedaily.com", ("ScienceDaily", "Science")),
        ("spectrum.ieee.org", ("IEEE Spectrum", "Engineering")),
        ("technologyreview.com", ("MIT Technology Review", "Science")),
        ("bbc.", ("BBC World", "World")),
        ("nytimes.com", ("The New York Times", "World")),
        ("theguardian.com", ("The Guardian", "World")),
        ("aljazeera.com", ("Al Jazeera", "World")),
        ("npr.org", ("NPR", "World")),
        ("dw.com", ("Deutsche Welle", "World")),
        ("economist.com", ("The Economist", "Economics")),
        ("aeon.co", ("Aeon", "Ideas")),
        ("lobste.rs", ("Lobsters", "Engineering")),
        ("dev.to", ("DEV Community", "Engineering")),
    )
    for token, meta in domain_map:
        if token in feed_url:
            return meta
    return "RSS Wire", None


async def fetch_bluesky_posts_with_status(
    query: str,
    limit: int = 15,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> Tuple[List[RawPost], Dict[str, Any]]:
    q = query.strip()
    token = await ensure_fresh_access_token("bluesky", user_id=user_id) if user_id is not None else None
    headers = {"Accept": "application/json", "User-Agent": "Samvad/1.0"}
    try:
        async with httpx.AsyncClient(timeout=6.0, headers=headers) as client:
            merged_entries: List[Tuple[Dict[str, Any], bool]] = []
            seen_uris: set[str] = set()
            resp = None

            def _add_bsky(items: List[Dict[str, Any]], from_feed_view: bool) -> None:
                for entry in items:
                    post_obj = entry.get("post", entry) if from_feed_view else entry
                    uri = str(post_obj.get("uri") or "")
                    if uri and uri in seen_uris:
                        continue
                    if uri:
                        seen_uris.add(uri)
                    merged_entries.append((entry, from_feed_view))

            if token and not q:
                timeline_limit = min(limit, 8)
                resp = await client.get(
                    "https://bsky.social/xrpc/app.bsky.feed.getTimeline",
                    params={"limit": timeline_limit},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if resp.status_code == 200:
                    _add_bsky(resp.json().get("feed", []), True)

            target_total = max(limit, 18) if (token and not q) else limit
            if len(merged_entries) < target_total:
                if q:
                    resp = await client.get(
                        "https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts",
                        params={"q": q, "limit": limit, "sort": "latest"},
                    )
                    if resp.status_code == 200:
                        _add_bsky(resp.json().get("posts", []), False)
                else:
                    hot_limit = max(6, int(limit * 0.65))
                    resp = await client.get(
                        "https://public.api.bsky.app/xrpc/app.bsky.feed.getFeed",
                        params={
                            "feed": "at://did:plc:z72i7hdynmk6r22z27h6tvur/app.bsky.feed.generator/whats-hot",
                            "limit": hot_limit,
                        },
                    )
                    if resp.status_code == 200:
                        _add_bsky(resp.json().get("feed", []), True)
                    remaining_slots = max(4, target_total - len(merged_entries))
                    if len(merged_entries) < target_total:
                        beat_query = BLUESKY_DISCOVERY_QUERIES[_next_rotation_step() % len(BLUESKY_DISCOVERY_QUERIES)]
                        search_resp = await client.get(
                            "https://public.api.bsky.app/xrpc/app.bsky.feed.searchPosts",
                            params={"q": beat_query, "limit": remaining_slots, "sort": "latest"},
                        )
                        if search_resp.status_code == 200:
                            resp = search_resp
                            _add_bsky(search_resp.json().get("posts", []), False)

            if not merged_entries and (resp is None or resp.status_code != 200):
                code = resp.status_code if resp is not None else "unknown"
                return [], {"status": "error", "detail": f"HTTP {code}", "count": 0}

            posts_by_uri: Dict[str, RawPost] = {}
            pending_replies: List[Tuple[str, PostComment]] = []

            for entry, is_feed_view in merged_entries[:limit]:
                item = entry.get("post", entry) if is_feed_view else entry
                reason = entry.get("reason") or {} if is_feed_view else {}
                record = item.get("record") or {}
                item_uri = str(item.get("uri") or "")

                reply_view = (entry.get("reply") or {}) if is_feed_view else {}
                reply_rec = record.get("reply") or {}
                parent_uri = str((reply_rec.get("parent") or {}).get("uri") or "")
                root_uri = str((reply_rec.get("root") or {}).get("uri") or "")
                is_reply = bool(reply_view.get("parent") or parent_uri)

                if not is_reply:
                    q_view = _bsky_extract_quoted_view(item.get("embed") or {})
                    if q_view:
                        q_uri = str(q_view.get("uri") or "")
                        orig_post = posts_by_uri.get(q_uri) or _bsky_raw_post_from_quote(q_view)
                        if orig_post:
                            if q_uri:
                                posts_by_uri.setdefault(q_uri, orig_post)
                            _append_comment_unique(orig_post, _bsky_comment(item))
                            continue
                    built = _bsky_raw_post(item, reason=reason)
                    if built and item_uri not in posts_by_uri:
                        posts_by_uri[item_uri or built.id] = built
                    continue

                comment = _bsky_comment(item)
                if not comment:
                    continue

                root_view = reply_view.get("root") if isinstance(reply_view.get("root"), dict) else None
                parent_view = reply_view.get("parent") if isinstance(reply_view.get("parent"), dict) else None
                anchor_view = root_view if (root_view and root_view.get("record")) else parent_view

                if anchor_view and anchor_view.get("record"):
                    anchor_uri = str(anchor_view.get("uri") or root_uri or parent_uri)
                    parent_post = posts_by_uri.get(anchor_uri)
                    if parent_post is None:
                        parent_post = _bsky_raw_post(anchor_view)
                        if parent_post:
                            posts_by_uri[anchor_uri] = parent_post
                    if parent_post:
                        if parent_view and root_view and parent_view.get("uri") != root_view.get("uri"):
                            _append_comment_unique(parent_post, _bsky_comment(parent_view))
                        _append_comment_unique(parent_post, comment)
                elif root_uri or parent_uri:
                    pending_replies.append((root_uri or parent_uri, comment))

            missing_uris = list({u for u, _ in pending_replies if u and u not in posts_by_uri})[:15]
            if missing_uris:
                gp_resp = await client.get(
                    "https://public.api.bsky.app/xrpc/app.bsky.feed.getPosts",
                    params=[("uris", u) for u in missing_uris],
                )
                if gp_resp.status_code == 200:
                    for pv in gp_resp.json().get("posts", []):
                        puri = str(pv.get("uri") or "")
                        built_parent = _bsky_raw_post(pv)
                        if puri and built_parent and puri not in posts_by_uri:
                            posts_by_uri[puri] = built_parent

            for target_uri, comment in pending_replies:
                parent_post = posts_by_uri.get(target_uri)
                if parent_post:
                    _append_comment_unique(parent_post, comment)

            results = list(posts_by_uri.values())
            return results, {"status": "ok", "count": len(results)}
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0}


async def fetch_bluesky_posts(query: str, limit: int = 8) -> List[RawPost]:
    posts, _ = await fetch_bluesky_posts_with_status(query, limit=limit)
    return posts


def _masto_raw_post(item: Dict[str, Any]) -> Optional[RawPost]:
    reblog = item.get("reblog")
    source_item = reblog or item
    raw_html = source_item.get("content", "")
    text, ext_urls = _clean_mastodon_html(raw_html)
    card = source_item.get("card") or {}
    card_url = _clean_external_url(card.get("url") or "")
    if card_url and card_url not in ext_urls:
        ext_urls.insert(0, card_url)
    if not text:
        text = (card.get("title") or card.get("description") or "").strip()
    if not text:
        return None

    acct = source_item.get("account", {})
    booster = item.get("account", {}) if reblog else {}

    masto_media = []
    video_ext_re = re.compile(r"\.(?:mp4|webm|mov|m4v|m3u8)(?:$|\?)", re.I)
    for attachment in source_item.get("media_attachments") or []:
        kind = (attachment.get("type") or "image").lower()
        media_url = attachment.get("url") or attachment.get("preview_url") or ""
        if media_url:
            if kind in {"video", "gifv"} or video_ext_re.search(media_url):
                norm_kind = "video"
            elif kind in {"image", "audio"}:
                norm_kind = kind
            else:
                norm_kind = "link"
            entry: Dict[str, Any] = {
                "type": norm_kind,
                "url": media_url,
                "thumbnail": attachment.get("preview_url"),
                "alt": attachment.get("description") or "",
            }
            if kind == "gifv":
                entry["loop"] = True
            masto_media.append(entry)
    if card_url and video_ext_re.search(card_url):
        if not any(m.get("type") == "video" for m in masto_media):
            masto_media.append({
                "type": "video",
                "url": card_url,
                "thumbnail": card.get("image") or "",
                "alt": (card.get("title") or card.get("description") or "Mastodon video").strip(),
            })
    elif card_url and not any(m.get("type") == "link" for m in masto_media):
        masto_media.append({
            "type": "link",
            "url": card_url,
            "title": (card.get("title") or "").strip(),
            "description": (card.get("description") or "").strip(),
            "thumbnail": card.get("image") or "",
            "domain": _url_domain(card_url) or (card.get("provider_name") or "").strip(),
        })
    media_type = masto_media[0]["type"] if len(masto_media) == 1 else ("mixed" if masto_media else "text")
    return RawPost(
        id=f"masto-{source_item.get('id', uuid.uuid4().hex[:8])}",
        platform=Platform.MASTODON,
        author=acct.get("display_name") or acct.get("username", "mastodon"),
        author_handle=f"@{acct.get('acct', 'user')}",
        author_followers=int(acct.get("followers_count", 0) or 0),
        url=source_item.get("url") or item.get("url") or "",
        created_at=source_item.get("created_at") or datetime.now(timezone.utc).isoformat(),
        text=text,
        language=source_item.get("language"),
        is_repost=bool(reblog),
        reposted_from=f"@{booster.get('acct')}" if reblog and booster.get("acct") else None,
        external_urls=ext_urls,
        media_type=media_type,
        likes=int(source_item.get("favourites_count", 0) or 0),
        reposts=int(source_item.get("reblogs_count", 0) or 0),
        replies=int(source_item.get("replies_count", 0) or 0),
        metadata={"media": masto_media} if masto_media else {},
    )


def _masto_quoted_status(source_item: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    q = source_item.get("quote")
    if isinstance(q, dict):
        qs = q.get("quoted_status")
        if isinstance(qs, dict) and qs.get("content"):
            return qs, str(qs.get("id") or "").strip()
        if q.get("content") and q.get("account"):
            return q, str(q.get("id") or "").strip()
        qid = str(q.get("quoted_status_id") or "").strip()
        if qid:
            return None, qid
    qid = str(source_item.get("quote_id") or "").strip()
    return None, qid


def _masto_comment(source_item: Dict[str, Any]) -> Optional[PostComment]:
    text, _ = _clean_mastodon_html(source_item.get("content", ""))
    if not text:
        return None
    acct = source_item.get("account", {})
    return PostComment(
        id=f"masto-{source_item.get('id', uuid.uuid4().hex[:8])}",
        author=acct.get("display_name") or acct.get("username", "mastodon"),
        author_handle=f"@{acct.get('acct', 'user')}",
        text=text,
        url=source_item.get("url") or "",
        created_at=source_item.get("created_at") or datetime.now(timezone.utc).isoformat(),
        likes=int(source_item.get("favourites_count", 0) or 0),
    )


async def fetch_mastodon_posts_with_status(
    query: str,
    limit: int = 15,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> Tuple[List[RawPost], Dict[str, Any]]:
    q = query.strip()
    token_rec = get_token_record("mastodon", user_id=user_id) if user_id is not None else None
    host = str(token_rec.get("instance") or "mastodon.social") if token_rec else "mastodon.social"
    req_urls: List[str] = []
    if token_rec and not q:
        req_urls = [f"https://{host}/api/v1/timelines/home"]
        req_headers = {
            "Accept": "application/json",
            "User-Agent": "Samvad/1.0",
            "Authorization": f"Bearer {token_rec['access_token']}",
        }
    elif q:
        tag = re.sub(r"[^a-zA-Z0-9]", "", q.split()[0]) or "technology"
        req_urls = [f"https://mastodon.social/api/v1/timelines/tag/{tag}"]
        req_headers = {"Accept": "application/json", "User-Agent": "Samvad/1.0"}
    else:
        step = _next_rotation_step()
        tag_a = MASTODON_DISCOVERY_TAGS[step % len(MASTODON_DISCOVERY_TAGS)]
        tag_b = MASTODON_DISCOVERY_TAGS[(step + 3) % len(MASTODON_DISCOVERY_TAGS)]
        req_urls = [
            f"https://mastodon.social/api/v1/timelines/tag/{tag_a}",
            f"https://mastodon.social/api/v1/timelines/tag/{tag_b}",
        ]
        req_headers = {"Accept": "application/json", "User-Agent": "Samvad/1.0"}
    try:
        async with httpx.AsyncClient(timeout=6.0, headers=req_headers) as client:
            per_url_limit = max(4, (limit + len(req_urls) - 1) // len(req_urls))
            resps = await asyncio.gather(
                *(client.get(u, params={"limit": per_url_limit}) for u in req_urls),
                return_exceptions=True,
            )
            rows: List[Dict[str, Any]] = []
            seen_ids: set[str] = set()
            resp = None
            for r_obj in resps:
                if isinstance(r_obj, Exception):
                    continue
                resp = r_obj
                if r_obj.status_code == 200:
                    for item_r in r_obj.json():
                        rid = str(item_r.get("id") or "")
                        if rid and rid in seen_ids:
                            continue
                        if rid:
                            seen_ids.add(rid)
                        rows.append(item_r)
            if token_rec and not q and len(rows) < limit + 6:
                tag_a = MASTODON_DISCOVERY_TAGS[_next_rotation_step() % len(MASTODON_DISCOVERY_TAGS)]
                extra_resps = await asyncio.gather(
                    client.get(f"https://{host}/api/v1/timelines/public", params={"limit": max(6, limit // 2)}),
                    client.get(f"https://mastodon.social/api/v1/timelines/public", params={"limit": 8, "only_media": "true"}),
                    client.get(f"https://mastodon.social/api/v1/timelines/tag/{tag_a}", params={"limit": 6}),
                    return_exceptions=True,
                )
                for extra_resp in extra_resps:
                    if isinstance(extra_resp, Exception) or extra_resp.status_code != 200:
                        continue
                    for r in extra_resp.json():
                        rid = str(r.get("id") or "")
                        if rid and rid in seen_ids:
                            continue
                        if rid:
                            seen_ids.add(rid)
                        rows.append(r)
                    resp = extra_resp
            elif not q:
                media_resp = await client.get(
                    "https://mastodon.social/api/v1/timelines/public",
                    params={"limit": 8, "only_media": "true"},
                )
                if media_resp.status_code == 200:
                    for r in media_resp.json():
                        rid = str(r.get("id") or "")
                        if rid and rid in seen_ids:
                            continue
                        if rid:
                            seen_ids.add(rid)
                        rows.append(r)
            if not rows and (resp is None or resp.status_code != 200):
                code = resp.status_code if resp is not None else "unknown"
                return [], {"status": "error", "detail": f"HTTP {code}", "count": 0}

            posts_by_id: Dict[str, RawPost] = {}
            pending_replies: List[Tuple[str, PostComment]] = []

            process_cap = max(limit, 24) if not q else limit
            for item in rows[:process_cap]:
                source_item = item.get("reblog") or item
                sid = str(source_item.get("id") or "")
                parent_id = str(source_item.get("in_reply_to_id") or "").strip()

                if not parent_id:
                    q_status, q_id = _masto_quoted_status(source_item)
                    if q_status:
                        built_orig = posts_by_id.get(q_id) or _masto_raw_post(q_status)
                        if built_orig:
                            if q_id:
                                posts_by_id.setdefault(q_id, built_orig)
                            _append_comment_unique(built_orig, _masto_comment(source_item))
                            continue
                    if q_id:
                        q_comment = _masto_comment(source_item)
                        if q_comment:
                            pending_replies.append((q_id, q_comment))
                            continue
                    built = _masto_raw_post(item)
                    if built and sid not in posts_by_id:
                        posts_by_id[sid or built.id] = built
                else:
                    comment = _masto_comment(source_item)
                    if comment:
                        pending_replies.append((parent_id, comment))

            missing_parent_ids = list({pid for pid, _ in pending_replies if pid and pid not in posts_by_id})[:8]
            if missing_parent_ids:
                parent_resps = await asyncio.gather(
                    *(client.get(f"https://{host}/api/v1/statuses/{pid}") for pid in missing_parent_ids),
                    return_exceptions=True,
                )
                for pid, presp in zip(missing_parent_ids, parent_resps):
                    if isinstance(presp, Exception) or presp.status_code != 200:
                        continue
                    pjson = presp.json()
                    built_parent = _masto_raw_post(pjson)
                    if built_parent and pid not in posts_by_id:
                        posts_by_id[pid] = built_parent

            for pid, comment in pending_replies:
                parent_post = posts_by_id.get(pid)
                if parent_post:
                    _append_comment_unique(parent_post, comment)

            results = list(posts_by_id.values())
            return results, {"status": "ok", "count": len(results)}
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0}


async def fetch_mastodon_posts(query: str, limit: int = 8) -> List[RawPost]:
    posts, _ = await fetch_mastodon_posts_with_status(query, limit=limit)
    return posts


def _clean_rss_description(raw_html: str) -> Tuple[str, int, int]:
    """Strip Hacker News / RSS boilerplate (Article URL, Comments URL, Points, # Comments) and return (text, points, comments)."""
    soup = BeautifulSoup(raw_html or "", "html.parser")
    text = soup.get_text(" ", strip=True)
    points = 0
    comments = 0
    m_pts = re.search(r"\bPoints:\s*(\d+)", text, flags=re.I)
    if m_pts:
        points = int(m_pts.group(1))
    m_com = re.search(r"#\s*Comments:\s*(\d+)", text, flags=re.I)
    if m_com:
        comments = int(m_com.group(1))
    # Strip trailing HN/RSS metadata boilerplate
    text = re.sub(r"\s*Article\s+URL:\s*https?://\S+", "", text, flags=re.I)
    text = re.sub(r"\s*Comments\s+URL:\s*(?:https?://\S+)?", "", text, flags=re.I)
    text = re.sub(r"\s*Points:\s*\d+", "", text, flags=re.I)
    text = re.sub(r"\s*#\s*Comments:\s*\d+", "", text, flags=re.I)
    text = re.sub(r"\s{2,}", " ", text).strip(" —-·:")
    return text, points, comments


def canonical_image_key(raw_url: str) -> str:
    """Normalize CDN image URLs across resize/width variants so the same photo deduplicates cleanly."""
    from urllib.parse import urlsplit

    raw = (raw_url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        host = (parts.netloc or "").lower()
        path = parts.path or ""
        # Normalize known responsive image CDN path tokens
        path = re.sub(r"/ace/(?:standard|ws)/\d+/", "/ace/standard/<w>/", path)
        path = re.sub(r"/news/\d+/", "/news/<w>/", path)
        path = re.sub(r"/image/fetch/[^/]+/", "/image/fetch/<opts>/", path)
        path = re.sub(r"/media_attachments/files/([^?#]+?)/(?:small|original)/", r"/media_attachments/files/\1/<size>/", path)
        path = re.sub(r"-\d{2,4}x\d{2,4}(?=\.[a-z]{3,4}$)", "", path, flags=re.I)
        return f"{host}{path}"
    except Exception:
        return raw.split("?", 1)[0]


def image_resolution_score(raw_url: str, width_hint: Optional[str] = None) -> int:
    """Estimate image pixel width from XML hints, query params, or CDN path tokens."""
    if width_hint and str(width_hint).strip().isdigit():
        return int(str(width_hint).strip())
    m_q = re.search(r"[?&](?:width|w|imwidth|s)=(\d{2,4})\b", raw_url or "", re.I)
    if m_q:
        return int(m_q.group(1))
    m_path = re.search(r"/(?:standard|ws|news)/(\d{2,4})/|_(\d{2,4})x\d{2,4}\b|-(\d{2,4})x\d{2,4}\.", raw_url or "", re.I)
    if m_path:
        for grp in m_path.groups():
            if grp:
                return int(grp)
    if "/original/" in (raw_url or ""):
        return 2000
    if "/small/" in (raw_url or ""):
        return 240
    return 0


def upgrade_original_image_url(raw_url: str) -> str:
    """Upgrade known unsigned CDN thumbnail URLs (BBC ichef, YouTube i.ytimg) to full resolution."""
    url = (raw_url or "").strip()
    if not url:
        return url
    # BBC ichef unsigned paths often default RSS feeds to tiny 240px thumbnails
    url = re.sub(
        r"^(https?://ichef\.bbci\.co\.uk/ace/(?:standard|ws))/\d{2,3}/",
        r"\1/976/",
        url,
        flags=re.I,
    )
    # YouTube unsigned video thumbnails in RSS/Atom default to 480x360 letterboxed hqdefault
    url = re.sub(
        r"^(https?://i\d?\.ytimg\.com/vi/[^/]+)/(?:mqdefault|hqdefault)\.jpg(\?.*)?$",
        r"\1/maxresdefault.jpg\2",
        url,
        flags=re.I,
    )
    return url


def _extract_rss_media(elem: ET.Element, alt: str = "") -> List[Dict[str, Any]]:
    media: List[Dict[str, Any]] = []
    seen_audio: set[str] = set()
    best_images: Dict[str, Tuple[int, int, str]] = {}
    img_exts = (".jpg", ".jpeg", ".png", ".webp", ".gif")
    audio_exts = (".mp3", ".m4a", ".ogg", ".opus", ".aac", ".wav")
    for child in elem.iter():
        local_tag = child.tag.split("}")[-1].lower()
        if local_tag not in {"content", "thumbnail", "enclosure"}:
            continue
        url = (child.attrib.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        mime = (child.attrib.get("type") or "").lower()
        medium = (child.attrib.get("medium") or "").lower()
        path_lower = url.split("?")[0].lower()
        if local_tag == "thumbnail" or medium == "image" or mime.startswith("image/") or path_lower.endswith(img_exts):
            upgraded_url = upgrade_original_image_url(url)
            img_key = canonical_image_key(upgraded_url) or upgraded_url
            res_score = image_resolution_score(upgraded_url, child.attrib.get("width"))
            tag_pri = 2 if local_tag in {"content", "enclosure"} else 1
            prev = best_images.get(img_key)
            if prev is None or (res_score, tag_pri) > (prev[0], prev[1]):
                best_images[img_key] = (res_score, tag_pri, upgraded_url)
            continue
        if (medium == "audio" or mime.startswith("audio/") or path_lower.endswith(audio_exts)) and url not in seen_audio:
            seen_audio.add(url)
            media.append({"type": "audio", "url": url, "alt": alt})
    for _, _, img_url in best_images.values():
        media.append({"type": "image", "url": img_url, "alt": alt})
    return media[:2]


def _parse_xml_feed_items(
    xml_text: str,
    *,
    platform: Platform,
    default_author: str,
    limit: int = 8,
    topic: Optional[str] = None,
) -> List[RawPost]:
    """Parse both RSS 2.0 (<item>) and Atom (<entry>) XML feeds cleanly."""
    from email.utils import parsedate_to_datetime

    root = ET.fromstring(xml_text)
    atom_ns = "{http://www.w3.org/2005/Atom}"
    results: List[RawPost] = []

    rss_items = root.findall(".//item")
    if rss_items:
        for idx, item in enumerate(rss_items[:limit]):
            title = html.unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            desc_html = item.findtext("description") or ""
            desc, points, comments_cnt = _clean_rss_description(desc_html)
            if desc and desc != link and desc.lower() != title.lower():
                text = f"{title}\n\n{desc}" if title else desc
            else:
                text = title
            if not text:
                continue
            created_iso = datetime.now(timezone.utc).isoformat()
            pub_raw = (item.findtext("pubDate") or "").strip()
            if pub_raw:
                try:
                    dt = parsedate_to_datetime(pub_raw)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    created_iso = dt.astimezone(timezone.utc).isoformat()
                except Exception:
                    pass
            rss_media = _extract_rss_media(item, alt=title)
            meta: Dict[str, Any] = {}
            if topic:
                meta["topic"] = topic
            if rss_media:
                meta["media"] = rss_media
            digest = hashlib.sha256((link or text).encode("utf-8")).hexdigest()[:12]
            results.append(
                RawPost(
                    id=f"{platform.value}-rss-{digest}",
                    platform=platform,
                    author=default_author,
                    author_handle=default_author.lower().replace(" ", "_"),
                    url=link,
                    created_at=created_iso,
                    text=text[:1400],
                    external_urls=[link] if link else [],
                    likes=points,
                    replies=comments_cnt,
                    views=0,
                    media_type=rss_media[0]["type"] if len(rss_media) == 1 else ("mixed" if rss_media else "text"),
                    metadata=meta,
                )
            )
        return results

    # Atom (<entry>) fallback (e.g. Reddit .rss, GitHub releases, arXiv Atom)
    atom_entries = root.findall(f".//{atom_ns}entry") or root.findall(".//entry")
    for idx, entry in enumerate(atom_entries[:limit]):
        title_el = entry.find(f"{atom_ns}title")
        if title_el is None:
            title_el = entry.find("title")
        title = html.unescape((title_el.text or "").strip()) if title_el is not None else ""

        link_el = entry.find(f"{atom_ns}link")
        if link_el is None:
            link_el = entry.find("link")
        link = link_el.attrib.get("href", "").strip() if link_el is not None else ""

        content_el = entry.find(f"{atom_ns}content")
        if content_el is None:
            content_el = entry.find("content")
        if content_el is None:
            content_el = entry.find(f"{atom_ns}summary")
        if content_el is None:
            content_el = entry.find("summary")
        desc_html = content_el.text or "" if content_el is not None else ""
        desc_soup = BeautifulSoup(desc_html, "html.parser")
        desc = desc_soup.get_text(" ", strip=True)

        author_el = entry.find(f"{atom_ns}author/{atom_ns}name")
        if author_el is None:
            author_el = entry.find("author/name")
        author = (author_el.text or "").strip() if author_el is not None else default_author

        updated_el = entry.find(f"{atom_ns}updated") or entry.find(f"{atom_ns}published")
        created_at = (updated_el.text or "").strip() if updated_el is not None else datetime.now(timezone.utc).isoformat()

        text = f"{title} — {desc}".strip(" —") if desc and desc != title else title
        if not text:
            continue
        ext_urls = [u for u in URL_RE.findall(desc) if "reddit.com" not in u]
        for a in desc_soup.find_all("a", href=True):
            href = a["href"]
            if href.startswith("http") and "reddit.com" not in href and href not in ext_urls:
                ext_urls.append(href)
        if link and (platform != Platform.REDDIT or "reddit.com" not in link):
            if link not in ext_urls:
                ext_urls.insert(0, link)
        atom_media = _extract_rss_media(entry, alt=title)
        atom_meta: Dict[str, Any] = {}
        if topic:
            atom_meta["topic"] = topic
        if atom_media:
            atom_meta["media"] = atom_media
        digest = hashlib.sha256((link or text).encode("utf-8")).hexdigest()[:12]
        results.append(
            RawPost(
                id=f"{platform.value}-atom-{digest}",
                platform=platform,
                author=author,
                author_handle=author,
                url=link,
                created_at=created_at,
                text=text[:1200],
                external_urls=ext_urls,
                media_type=atom_media[0]["type"] if len(atom_media) == 1 else ("mixed" if atom_media else "text"),
                metadata=atom_meta,
            )
        )
    return results


async def fetch_reddit_posts_with_status(query: str, limit: int = 8) -> Tuple[List[RawPost], Dict[str, Any]]:
    q = query.strip()
    headers = {
        "User-Agent": "Samvad/1.0 (https://github.com/samvad; cross-platform-signal-reader)",
        "Accept": "application/json, application/atom+xml, application/xml;q=0.9",
    }
    json_url = "https://www.reddit.com/search.json" if q else "https://www.reddit.com/r/science+technology+worldnews/hot.json"
    json_params = {"q": q, "limit": limit, "sort": "relevance", "t": "week"} if q else {"limit": limit}

    try:
        async with httpx.AsyncClient(timeout=6.0, headers=headers, follow_redirects=True) as client:
            resp = await client.get(json_url, params=json_params)
            if resp.status_code == 200:
                children = resp.json().get("data", {}).get("children", [])
                results: List[RawPost] = []
                for child in children:
                    d = child.get("data", {})
                    title = html.unescape((d.get("title") or "").strip())
                    selftext = html.unescape((d.get("selftext") or "").strip())
                    body = f"{title}\n\n{selftext}".strip() if selftext else title
                    if not body:
                        continue
                    ext_url = d.get("url_overridden_by_dest") or d.get("url") or ""
                    ext_urls = [ext_url] if ext_url and "reddit.com" not in ext_url else []
                    created_utc = d.get("created_utc")
                    created_iso = (
                        datetime.fromtimestamp(created_utc, tz=timezone.utc).isoformat()
                        if created_utc
                        else datetime.now(timezone.utc).isoformat()
                    )
                    reddit_media = []
                    raw_thumb = str(d.get("thumbnail") or "")
                    safe_thumb = raw_thumb if raw_thumb.startswith(("http://", "https://")) else ""
                    if d.get("is_video"):
                        rvid = (d.get("secure_media") or {}).get("reddit_video") or {}
                        video_url = rvid.get("hls_url") or rvid.get("fallback_url")
                        if video_url:
                            reddit_media.append({"type": "video", "url": video_url, "thumbnail": safe_thumb, "alt": title})
                    elif d.get("post_hint") == "image" or str(d.get("url_overridden_by_dest", "")).lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif")):
                        image_url = d.get("url_overridden_by_dest") or d.get("url") or ""
                        if image_url:
                            reddit_media.append({"type": "image", "url": image_url, "thumbnail": safe_thumb, "alt": title})
                    score = int(d.get("score") or d.get("ups") or 0)
                    num_comments = int(d.get("num_comments") or 0)
                    results.append(
                        RawPost(
                            id=f"reddit-{d.get('id', uuid.uuid4().hex[:8])}",
                            platform=Platform.REDDIT,
                            author=f"u/{d.get('author', 'redditor')}",
                            author_handle=f"u/{d.get('author', 'redditor')}",
                            url=f"https://www.reddit.com{d.get('permalink', '')}",
                            created_at=created_iso,
                            text=body[:1400],
                            is_repost=bool(d.get("crosspost_parent_list")),
                            external_urls=ext_urls,
                            likes=score,
                            replies=num_comments,
                            views=0,
                            media_type=reddit_media[0]["type"] if len(reddit_media) == 1 else ("mixed" if reddit_media else "text"),
                            metadata={"media": reddit_media} if reddit_media else {},
                        )
                    )
                return results, {"status": "ok", "count": len(results), "mode": "json"}

            # Fallback to Reddit official Atom RSS feed when JSON returns 403/429
            rss_url = (
                f"https://www.reddit.com/search.rss?q={quote_plus(q)}&sort=relevance"
                if q
                else "https://www.reddit.com/r/science+technology/hot.rss"
            )
            rss_resp = await client.get(rss_url)
            if rss_resp.status_code == 200:
                parsed = _parse_xml_feed_items(rss_resp.text, platform=Platform.REDDIT, default_author="Reddit", limit=limit)
                return parsed, {"status": "ok", "count": len(parsed), "mode": "atom-fallback"}

            return [], {"status": "error", "detail": f"HTTP {resp.status_code} (fallback HTTP {rss_resp.status_code})", "count": 0}
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0}


async def fetch_reddit_posts(query: str, limit: int = 8) -> List[RawPost]:
    posts, _ = await fetch_reddit_posts_with_status(query, limit=limit)
    return posts


async def fetch_rss_posts_with_status(
    feed_urls: Optional[List[str]] = None,
    limit: int = 12,
) -> Tuple[List[RawPost], Dict[str, Any]]:
    if feed_urls is not None and len(feed_urls) == 0:
        return [], {"status": "ok", "count": 0, "sites": [], "site_count": 0, "detail": "no sites selected"}

    use_cache = feed_urls is None
    feed_specs: List[Tuple[str, str, Optional[str]]] = (
        [(u, *_infer_rss_meta(u)) for u in feed_urls]
        if feed_urls is not None
        else [(s["url"], s["name"], s["topic"]) for s in get_global_content_sites()]
    )
    results: List[RawPost] = []
    errors: List[str] = []
    active_sites: List[str] = []
    now = time.monotonic()
    sem = asyncio.Semaphore(10)

    try:
        async with httpx.AsyncClient(
            timeout=6.0,
            follow_redirects=True,
            headers={"User-Agent": "Samvad/1.0 (+https://sam-vaad.online)"},
        ) as client:
            async def _fetch_one(spec: Tuple[str, str, Optional[str]]) -> List[RawPost]:
                f_url, label, topic = spec
                if use_cache:
                    cached = _RSS_SITE_CACHE.get(f_url)
                    if cached and (now - cached[0]) < _RSS_CACHE_TTL_SECONDS:
                        return list(cached[1][:limit])
                async with sem:
                    resp = await client.get(f_url)
                if resp.status_code != 200:
                    errors.append(f"{label}: HTTP {resp.status_code}")
                    return []
                parsed = _parse_xml_feed_items(
                    resp.text,
                    platform=Platform.RSS,
                    default_author=label,
                    limit=limit,
                    topic=topic,
                )
                if use_cache:
                    _RSS_SITE_CACHE[f_url] = (time.monotonic(), parsed)
                return parsed

            batches = await asyncio.gather(*(_fetch_one(spec) for spec in feed_specs), return_exceptions=True)
            for spec, batch in zip(feed_specs, batches):
                if isinstance(batch, Exception):
                    errors.append(f"{spec[1]}: {batch}")
                elif isinstance(batch, list):
                    if batch:
                        active_sites.append(spec[1])
                    results.extend(batch)
        status = "ok" if results or not errors else "error"
        return results, {
            "status": status,
            "count": len(results),
            "sites": active_sites,
            "site_count": len(active_sites),
            "detail": "; ".join(errors) if errors else "ok",
        }
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0, "sites": [], "site_count": 0}


async def fetch_rss_posts(feed_url: str = "https://hnrss.org/frontpage", limit: int = 6) -> List[RawPost]:
    posts, _ = await fetch_rss_posts_with_status([feed_url], limit=limit)
    return posts


async def resolve_connector_source(raw_input: str, kind: str = "auto") -> Dict[str, str]:
    """
    Resolve a human-friendly YouTube channel, Substack publication, podcast URL,
    or website address into a concrete public RSS/Atom/JSON feed URL.
    """
    import json as _json
    from urllib.parse import urljoin, urlsplit
    from app.services.reader import fetch_public_text_resource

    val = (raw_input or "").strip()
    if not val:
        raise ValueError("Enter a URL or @handle to connect")
    k = (kind or "auto").strip().lower()

    # Substack handle shorthand (e.g. "simonwillison" or "@platformer" or "astral.substack.com")
    if k == "substack" and not val.startswith(("http://", "https://")):
        slug = val.lstrip("@").strip().rstrip("/")
        if "." in slug:
            return {
                "feed_url": f"https://{slug}/feed",
                "title": slug.split(".")[0].title(),
                "kind": "substack",
                "site_url": f"https://{slug}",
            }
        return {
            "feed_url": f"https://{slug}.substack.com/feed",
            "title": slug.title(),
            "kind": "substack",
            "site_url": f"https://{slug}.substack.com",
        }

    # YouTube handle shorthand (e.g. "@3blue1brown")
    if k == "youtube" and not val.startswith(("http://", "https://")):
        handle = val if val.startswith("@") else f"@{val}"
        val = f"https://www.youtube.com/{handle}"

    if not val.startswith(("http://", "https://")):
        val = f"https://{val}"

    parsed = urlsplit(val)
    host = (parsed.hostname or "").lower()

    # Direct YouTube channel ID URL
    if "youtube.com" in host or "youtu.be" in host:
        m_cid = re.search(r"/channel/(UC[\w-]+)", parsed.path)
        if m_cid:
            cid = m_cid.group(1)
            return {
                "feed_url": f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
                "title": f"YouTube ({cid[:10]}…)",
                "kind": "youtube",
                "site_url": val,
            }
        final_url, _, body = await fetch_public_text_resource(val)
        m_chan = re.search(r'"(?:channelId|externalId)"\s*:\s*"(UC[\w-]+)"', body) or re.search(
            r"youtube\.com/channel/(UC[\w-]+)", body
        )
        if not m_chan:
            raise ValueError("Could not find a YouTube channel ID at that URL")
        cid = m_chan.group(1)
        soup = BeautifulSoup(body, "html.parser")
        title = (soup.title.get_text(" ", strip=True) if soup.title else "").replace(" - YouTube", "").strip()
        return {
            "feed_url": f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
            "title": title or parsed.path.strip("/") or "YouTube Channel",
            "kind": "youtube",
            "site_url": final_url,
        }

    # Substack full URL
    if "substack.com" in host:
        base = f"{parsed.scheme}://{parsed.netloc}"
        feed_url = val if parsed.path.rstrip("/").endswith("/feed") else f"{base}/feed"
        return {
            "feed_url": feed_url,
            "title": host.split(".")[0].title(),
            "kind": "substack",
            "site_url": base,
        }

    # Apple Podcasts show URL -> official iTunes lookup
    if "podcasts.apple.com" in host:
        m_pod = re.search(r"/id(\d+)", parsed.path)
        if m_pod:
            _, _, lookup_body = await fetch_public_text_resource(
                f"https://itunes.apple.com/lookup?id={m_pod.group(1)}"
            )
            data = _json.loads(lookup_body)
            results = data.get("results") or []
            if results and results[0].get("feedUrl"):
                return {
                    "feed_url": str(results[0]["feedUrl"]),
                    "title": str(results[0].get("collectionName") or "Podcast"),
                    "kind": "podcast",
                    "site_url": val,
                }

    # Direct feed or HTML auto-discovery
    final_url, ctype, body = await fetch_public_text_resource(val)
    stripped = body.lstrip()
    if (
        "xml" in ctype
        or "rss" in ctype
        or "atom" in ctype
        or stripped.startswith(("<?xml", "<rss", "<feed"))
    ):
        detected_kind = "podcast" if (k == "podcast" or "<enclosure" in body[:12000] and "audio/" in body[:12000]) else (k if k != "auto" else "rss")
        title_guess = ""
        try:
            root = ET.fromstring(body)
            title_guess = (root.findtext(".//channel/title") or root.findtext(".//{http://www.w3.org/2005/Atom}title") or "").strip()
        except Exception:
            pass
        return {
            "feed_url": final_url,
            "title": title_guess or host,
            "kind": detected_kind,
            "site_url": final_url,
        }

    if "json" in ctype or stripped.startswith("{"):
        return {"feed_url": final_url, "title": host, "kind": "rss", "site_url": final_url}

    soup = BeautifulSoup(body, "html.parser")
    alt_link = soup.find(
        "link",
        attrs={"rel": lambda r: r and "alternate" in (r if isinstance(r, list) else str(r).split())},
        type=lambda t: t and any(tok in t.lower() for tok in ("rss", "atom", "feed+json", "xml")),
    )
    if alt_link and alt_link.get("href"):
        feed_url = urljoin(final_url, str(alt_link["href"]).strip())
        title = (alt_link.get("title") or (soup.title.get_text(" ", strip=True) if soup.title else "") or host).strip()
        return {"feed_url": feed_url, "title": title[:120], "kind": k if k != "auto" else "rss", "site_url": final_url}

    raise ValueError(f"No RSS/Atom/JSON feed auto-discovered at {host}. Try passing the direct feed URL or use a custom JS connector.")


def _graph_error_detail(resp: httpx.Response, prefix: str) -> str:
    try:
        err = resp.json().get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("type")
            code = err.get("code")
            if msg:
                return f"{prefix} HTTP {resp.status_code}: {msg}" + (f" (code {code})" if code else "")
    except Exception:
        pass
    return f"{prefix} HTTP {resp.status_code}"


async def _resolve_meta_token_async(
    platform: str,
    ai_config: Optional[AIConfig] = None,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> Optional[str]:
    user_tok = await ensure_fresh_access_token(platform, user_id=user_id) if user_id is not None else None
    return (
        user_tok
        or (ai_config.meta_access_token if ai_config else None)
        or os.getenv("META_ACCESS_TOKEN")
    )


async def fetch_threads_posts_with_status(
    ai_config: Optional[AIConfig] = None,
    limit: int = 10,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> Tuple[List[RawPost], Dict[str, Any]]:
    """Unified Threads Graph API connector supporting OAuth token, settings token, or env token."""
    token = await _resolve_meta_token_async("threads", ai_config, user_id=user_id)
    if not token:
        return [], {"status": "needs_auth", "detail": "Connect Threads OAuth or set META_ACCESS_TOKEN", "count": 0}

    url = "https://graph.threads.net/v1.0/me/threads"
    params = {
        "fields": "id,text,timestamp,permalink,username,media_type,media_url,thumbnail_url,is_quote_post",
        "limit": limit,
        "access_token": token,
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, params=params)
            if resp.status_code != 200:
                detail = _graph_error_detail(resp, "Threads Graph")
                if token.startswith("EAA"):
                    detail += " — Threads API requires its own Threads OAuth token (THREADS_APP_ID), not a Facebook Login token"
                return [], {"status": "error", "detail": detail, "count": 0}
            rows = resp.json().get("data", [])
            results: List[RawPost] = []
            for row in rows:
                txt = (row.get("text") or "").strip()
                if not txt:
                    continue
                username = row.get("username", "threads_user")
                media_type_raw = str(row.get("media_type") or "TEXT").lower()
                media_url = row.get("media_url")
                kind = "video" if media_type_raw == "video" else "image" if media_type_raw in {"image", "carousel_album"} else "text"
                media = [{"type": kind, "url": media_url, "thumbnail": row.get("thumbnail_url"), "alt": "Threads attachment"}] if media_url else []
                results.append(
                    RawPost(
                        id=f"th-meta-{row.get('id', uuid.uuid4().hex[:8])}",
                        platform=Platform.THREADS,
                        author=f"@{username}",
                        author_handle=f"@{username}",
                        author_verified=True,
                        url=row.get("permalink") or "",
                        created_at=row.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                        text=txt,
                        is_repost=bool(row.get("is_quote_post", False)),
                        external_urls=URL_RE.findall(txt),
                        media_type=kind if media else "text",
                        metadata={"media": media} if media else {},
                    )
                )
            return results, {"status": "ok", "count": len(results)}
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0}


async def fetch_threads_posts(limit: int = 10, ai_config: Optional[AIConfig] = None) -> List[RawPost]:
    posts, _ = await fetch_threads_posts_with_status(ai_config=ai_config, limit=limit)
    return posts


async def fetch_meta_threads_posts(ai_config: Optional[AIConfig] = None, limit: int = 10) -> List[RawPost]:
    posts, _ = await fetch_threads_posts_with_status(ai_config=ai_config, limit=limit)
    return posts


_X_USER_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_X_FEED_CACHE: Dict[Tuple[str, str], Tuple[float, List[RawPost]]] = {}
_X_COOLDOWN_UNTIL: Dict[str, float] = {}
_X_FEED_CACHE_TTL_SECONDS = 180.0
_X_USER_CACHE_TTL_SECONDS = 3600.0


def _clear_x_cache() -> None:
    _X_USER_CACHE.clear()
    _X_FEED_CACHE.clear()
    _X_COOLDOWN_UNTIL.clear()


def _x_retry_wait_seconds(resp: httpx.Response, default_seconds: int = 900) -> int:
    reset_hdr = resp.headers.get("x-rate-limit-reset") if hasattr(resp, "headers") else None
    if reset_hdr:
        try:
            delta = int(float(reset_hdr) - time.time())
            if 15 <= delta <= 86400:
                return delta
        except Exception:
            pass
    return default_seconds


async def fetch_x_posts_with_status(
    query: str = "",
    limit: int = 10,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> Tuple[List[RawPost], Dict[str, Any]]:
    oauth_tok = await ensure_fresh_access_token("x", user_id=user_id) if user_id is not None else None
    token = oauth_tok or os.getenv("X_BEARER_TOKEN")
    if not token:
        return [], {"status": "needs_auth", "detail": "Connect X OAuth or set X_BEARER_TOKEN", "count": 0}
    q = query.strip()
    cache_key = (token, q)
    now_mono = time.monotonic()

    cooldown_until = _X_COOLDOWN_UNTIL.get(token, 0.0)
    if cooldown_until > now_mono:
        rem_mins = max(1, round((cooldown_until - now_mono) / 60))
        cached = _X_FEED_CACHE.get(cache_key)
        if cached and cached[1]:
            return list(cached[1][:limit]), {
                "status": "ok",
                "count": min(len(cached[1]), limit),
                "detail": f"cached (X API cooldown · retries in ~{rem_mins}m)",
            }
        return [], {
            "status": "error",
            "detail": f"X API rate-limited (HTTP 429 · retries in ~{rem_mins}m) — browse x.com with Samvad extension for zero-limit sync",
            "count": 0,
        }

    cached = _X_FEED_CACHE.get(cache_key)
    if cached and (now_mono - cached[0]) < _X_FEED_CACHE_TTL_SECONDS:
        return list(cached[1][:limit]), {"status": "ok", "count": min(len(cached[1]), limit), "detail": "cached"}

    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            if query.strip() and not oauth_tok:
                # App-only bearer token supports recent search directly
                resp = await client.get(
                    "https://api.twitter.com/2/tweets/search/recent",
                    params={
                        "query": f"{query.strip()} -is:retweet",
                        "max_results": max(10, min(limit, 50)),
                        "tweet.fields": "created_at,text,note_tweet,public_metrics,attachments,entities,author_id,referenced_tweets",
                        "expansions": "attachments.media_keys,author_id,referenced_tweets.id,referenced_tweets.id.author_id",
                        "media.fields": "type,url,preview_image_url,alt_text,variants",
                        "user.fields": "name,username,verified",
                    },
                    headers=headers,
                )
                default_user = {"name": "X User", "username": "x"}
            else:
                user_cached = _X_USER_CACHE.get(token)
                if user_cached and (now_mono - user_cached[0]) < _X_USER_CACHE_TTL_SECONDS:
                    default_user = user_cached[1]
                else:
                    me = await client.get(
                        "https://api.x.com/2/users/me",
                        params={"user.fields": "name,username,profile_image_url"},
                        headers=headers,
                    )
                    if me.status_code == 429:
                        wait_s = _x_retry_wait_seconds(me)
                        _X_COOLDOWN_UNTIL[token] = time.monotonic() + wait_s
                        stale = _X_FEED_CACHE.get(cache_key)
                        if stale and stale[1]:
                            return list(stale[1][:limit]), {"status": "ok", "count": min(len(stale[1]), limit), "detail": "cached (429 fallback)"}
                        return [], {
                            "status": "error",
                            "detail": f"X /users/me HTTP 429 (retries in ~{max(1, round(wait_s / 60))}m) — browse x.com with Samvad extension for zero-limit sync",
                            "count": 0,
                        }
                    if me.status_code != 200:
                        return [], {"status": "error", "detail": f"X /users/me HTTP {me.status_code}", "count": 0}
                    default_user = me.json().get("data", {})
                    if default_user.get("id"):
                        _X_USER_CACHE[token] = (time.monotonic(), default_user)
                # Prefer reverse_chronological home timeline when authorized, falling back to user tweets
                resp = await client.get(
                    f"https://api.x.com/2/users/{default_user['id']}/timelines/reverse_chronological",
                    params={
                        "max_results": max(5, min(limit, 100)),
                        "tweet.fields": "created_at,text,note_tweet,public_metrics,attachments,entities,author_id,referenced_tweets",
                        "expansions": "attachments.media_keys,author_id,referenced_tweets.id,referenced_tweets.id.author_id",
                        "media.fields": "type,url,preview_image_url,alt_text,variants",
                        "user.fields": "name,username,verified",
                    },
                    headers=headers,
                )
                if resp.status_code in {401, 403, 404}:
                    resp = await client.get(
                        f"https://api.x.com/2/users/{default_user['id']}/tweets",
                        params={
                            "max_results": max(5, min(limit, 100)),
                            "tweet.fields": "created_at,text,note_tweet,public_metrics,attachments,entities,referenced_tweets",
                            "expansions": "attachments.media_keys,referenced_tweets.id,referenced_tweets.id.author_id",
                            "media.fields": "type,url,preview_image_url,alt_text,variants",
                            "user.fields": "name,username,verified",
                        },
                        headers=headers,
                    )

            if resp.status_code == 429:
                wait_s = _x_retry_wait_seconds(resp)
                _X_COOLDOWN_UNTIL[token] = time.monotonic() + wait_s
                stale = _X_FEED_CACHE.get(cache_key)
                if stale and stale[1]:
                    return list(stale[1][:limit]), {"status": "ok", "count": min(len(stale[1]), limit), "detail": "cached (429 fallback)"}
                return [], {
                    "status": "error",
                    "detail": f"X API HTTP 429 (retries in ~{max(1, round(wait_s / 60))}m) — X Free/Basic tiers limit timeline API; browse x.com with Samvad extension for continuous sync",
                    "count": 0,
                }
            if resp.status_code != 200:
                return [], {"status": "error", "detail": f"X API HTTP {resp.status_code}", "count": 0}
            data = resp.json()
            media_by_key = {m["media_key"]: m for m in data.get("includes", {}).get("media", [])}
            users_by_id = {u["id"]: u for u in data.get("includes", {}).get("users", [])}
            tweets_by_id = {t["id"]: t for t in data.get("includes", {}).get("tweets", [])}

            def _x_full_text(t_row: Dict[str, Any]) -> str:
                note_obj = t_row.get("note_tweet")
                base = (note_obj.get("text") if isinstance(note_obj, dict) else "") or t_row.get("text", "")
                entities = (note_obj.get("entities") if isinstance(note_obj, dict) else None) or t_row.get("entities") or {}
                for u in entities.get("urls") or []:
                    short = u.get("url")
                    expanded = u.get("unwound_url") or u.get("expanded_url")
                    if short and expanded and "twitter.com" not in expanded and "x.com" not in expanded:
                        base = base.replace(short, expanded)
                return base.strip()

            def _build_x_raw_post(
                t_row: Dict[str, Any],
                *,
                is_repost: bool = False,
                reposted_from: Optional[str] = None,
            ) -> RawPost:
                t_author = users_by_id.get(t_row.get("author_id"), default_user)
                t_user = t_author.get("username", "x")
                tweet_url = f"https://x.com/{t_user}/status/{t_row['id']}"

                t_media = []
                for key in (t_row.get("attachments") or {}).get("media_keys", []):
                    item = media_by_key.get(key, {})
                    kind = str(item.get("type") or "photo").lower()
                    if kind in {"video", "animated_gif"}:
                        all_variants = item.get("variants") or []
                        mp4_variants = [
                            v for v in all_variants
                            if v.get("content_type") == "video/mp4" and v.get("url")
                        ]
                        mp4_variants.sort(key=lambda v: int(v.get("bit_rate") or 0), reverse=True)
                        hls_variants = [
                            v for v in all_variants
                            if v.get("url") and (
                                "mpegurl" in str(v.get("content_type") or "").lower()
                                or ".m3u8" in str(v.get("url") or "").lower()
                            )
                        ]
                        chosen_video_url = (
                            mp4_variants[0]["url"]
                            if mp4_variants
                            else (hls_variants[0]["url"] if hls_variants else "")
                        )
                        if chosen_video_url:
                            t_media.append({
                                "type": "video",
                                "url": chosen_video_url,
                                "thumbnail": item.get("preview_image_url") or "",
                                "alt": item.get("alt_text") or "X video",
                            })
                        elif item.get("preview_image_url"):
                            t_media.append({
                                "type": "video_poster",
                                "url": tweet_url,
                                "thumbnail": item["preview_image_url"],
                                "alt": item.get("alt_text") or "Watch video on X",
                            })
                    else:
                        media_url = item.get("url") or item.get("preview_image_url")
                        if media_url:
                            t_media.append({
                                "type": "image",
                                "url": media_url,
                                "thumbnail": item.get("preview_image_url"),
                                "alt": item.get("alt_text") or "",
                            })

                t_urls: List[str] = []
                url_entities = ((t_row.get("note_tweet") or {}).get("entities") or {}).get("urls") or (t_row.get("entities") or {}).get("urls") or []
                for u in url_entities:
                    exp = u.get("unwound_url") or u.get("expanded_url") or ""
                    if exp and "twitter.com" not in exp and "x.com" not in exp:
                        if exp not in t_urls:
                            t_urls.append(exp)
                        if u.get("title") and not any(m.get("type") == "link" for m in t_media):
                            imgs = u.get("images") or []
                            thumb = imgs[0].get("url") if imgs and isinstance(imgs[0], dict) else ""
                            t_media.append({
                                "type": "link",
                                "url": _clean_external_url(exp) or exp,
                                "title": str(u.get("title") or "").strip(),
                                "description": str(u.get("description") or "").strip(),
                                "thumbnail": thumb,
                                "domain": _url_domain(exp),
                            })

                t_metrics = t_row.get("public_metrics", {})
                return RawPost(
                    id=f"x-oauth-{t_row['id']}",
                    platform=Platform.X,
                    author=t_author.get("name") or t_user,
                    author_handle=f"@{t_user}",
                    author_verified=bool(t_author.get("verified", False)),
                    url=tweet_url,
                    created_at=t_row.get("created_at") or datetime.now(timezone.utc).isoformat(),
                    text=_x_full_text(t_row),
                    is_repost=is_repost,
                    reposted_from=reposted_from,
                    external_urls=t_urls,
                    media_type=t_media[0]["type"] if len(t_media) == 1 else ("mixed" if t_media else "text"),
                    metadata={"media": t_media} if t_media else {},
                    likes=int(t_metrics.get("like_count", 0)),
                    reposts=int(t_metrics.get("retweet_count", 0)),
                    replies=int(t_metrics.get("reply_count", 0)),
                    views=int(t_metrics.get("impression_count", 0) or 0),
                )

            posts_by_id: Dict[str, RawPost] = {}
            for row in data.get("data", []) or []:
                refs = row.get("referenced_tweets") or []
                rt_ref = next((r for r in refs if r.get("type") == "retweeted"), None)
                quote_or_reply_ref = next((r for r in refs if r.get("type") in {"quoted", "replied_to"}), None)
                row_author = users_by_id.get(row.get("author_id"), default_user)
                row_username = row_author.get("username", "x")

                if rt_ref and rt_ref.get("id") in tweets_by_id:
                    orig_row = tweets_by_id[rt_ref["id"]]
                    oid = str(orig_row["id"])
                    if oid not in posts_by_id:
                        posts_by_id[oid] = _build_x_raw_post(orig_row, is_repost=True, reposted_from=f"@{row_username}")
                    continue

                if quote_or_reply_ref and quote_or_reply_ref.get("id") in tweets_by_id:
                    orig_row = tweets_by_id[quote_or_reply_ref["id"]]
                    oid = str(orig_row["id"])
                    orig_post = posts_by_id.get(oid) or _build_x_raw_post(orig_row)
                    posts_by_id.setdefault(oid, orig_post)
                    c_text = re.sub(r"\s*https://t\.co/\w+$", "", _x_full_text(row)).strip()
                    if c_text:
                        _append_comment_unique(
                            orig_post,
                            PostComment(
                                id=f"x-oauth-{row['id']}",
                                author=row_author.get("name") or row_username,
                                author_handle=f"@{row_username}",
                                text=c_text,
                                url=f"https://x.com/{row_username}/status/{row['id']}",
                                created_at=row.get("created_at") or datetime.now(timezone.utc).isoformat(),
                                likes=int((row.get("public_metrics") or {}).get("like_count", 0)),
                            ),
                        )
                    continue

                if quote_or_reply_ref and quote_or_reply_ref.get("type") == "replied_to":
                    # Drop unresolved orphan replies whose parent tweet wasn't returned
                    continue

                rid = str(row["id"])
                if rid not in posts_by_id:
                    posts_by_id[rid] = _build_x_raw_post(row)

            results = list(posts_by_id.values())
            _X_FEED_CACHE[cache_key] = (time.monotonic(), list(results))
            return results[:limit], {"status": "ok", "count": min(len(results), limit)}
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0}


async def fetch_x_posts(limit: int = 10, query: str = "") -> List[RawPost]:
    posts, _ = await fetch_x_posts_with_status(query=query, limit=limit)
    return posts


async def fetch_facebook_posts_with_status(
    ai_config: Optional[AIConfig] = None,
    limit: int = 10,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> Tuple[List[RawPost], Dict[str, Any]]:
    token = await _resolve_meta_token_async("facebook", ai_config, user_id=user_id)
    if not token:
        return [], {"status": "needs_auth", "detail": "Connect Facebook/Meta OAuth or set META_ACCESS_TOKEN", "count": 0}
    try:
        results: List[RawPost] = []
        seen_ids: set[str] = set()
        errors: List[str] = []

        def _append_fb_rows(rows: List[Dict[str, Any]], author_name: str, handle: str) -> None:
            for row in rows:
                rid = str(row.get("id") or "")
                if not rid or rid in seen_ids:
                    continue
                text = (row.get("message") or row.get("story") or "").strip()
                if not text:
                    continue
                seen_ids.add(rid)
                media = [{"type": "image", "url": row["full_picture"], "alt": "Facebook post image"}] if row.get("full_picture") else []
                results.append(
                    RawPost(
                        id=f"fb-meta-{rid}",
                        platform=Platform.FACEBOOK,
                        author=author_name,
                        author_handle=handle,
                        url=row.get("permalink_url") or "",
                        created_at=row.get("created_time") or datetime.now(timezone.utc).isoformat(),
                        text=text,
                        external_urls=URL_RE.findall(text),
                        media_type="image" if media else "text",
                        metadata={"media": media} if media else {},
                    )
                )

        async with httpx.AsyncClient(timeout=8.0) as client:
            # 1. Personal profile posts (works when user_posts permission is granted)
            resp = await client.get(
                "https://graph.facebook.com/v21.0/me/posts",
                params={"fields": "id,message,story,created_time,permalink_url,full_picture", "limit": limit, "access_token": token},
            )
            if resp.status_code != 200:
                resp = await client.get(
                    "https://graph.facebook.com/v21.0/me/feed",
                    params={"fields": "id,message,story,created_time,permalink_url,full_picture", "limit": limit, "access_token": token},
                )
            if resp.status_code == 200:
                _append_fb_rows(resp.json().get("data", []), "Facebook Account", "facebook")
            else:
                errors.append(_graph_error_detail(resp, "Facebook /me"))

            # 2. Authorized Facebook Pages (works with Facebook Login for Business: pages_show_list + pages_read_engagement)
            pages_resp = await client.get(
                "https://graph.facebook.com/v21.0/me/accounts",
                params={"fields": "id,name,access_token", "limit": 5, "access_token": token},
            )
            if pages_resp.status_code == 200:
                for page in (pages_resp.json().get("data") or [])[:5]:
                    page_id = page.get("id")
                    if not page_id:
                        continue
                    page_name = page.get("name") or "Facebook Page"
                    page_tok = page.get("access_token") or token
                    p_resp = await client.get(
                        f"https://graph.facebook.com/v21.0/{page_id}/posts",
                        params={"fields": "id,message,story,created_time,permalink_url,full_picture", "limit": limit, "access_token": page_tok},
                    )
                    if p_resp.status_code == 200:
                        _append_fb_rows(p_resp.json().get("data", []), page_name, f"@{page_name.lower().replace(' ', '')}")
                    else:
                        errors.append(_graph_error_detail(p_resp, f"Page {page_name}"))
            elif not results and pages_resp.status_code != 404:
                errors.append(_graph_error_detail(pages_resp, "Facebook /me/accounts"))

        if results:
            return results[:limit], {"status": "ok", "count": len(results[:limit])}
        if errors and resp.status_code != 200:
            return [], {"status": "error", "detail": "; ".join(errors), "count": 0}
        return [], {
            "status": "ok",
            "count": 0,
            "detail": "Connected, 0 posts returned (Meta API only returns your own posts with user_posts or authorized Facebook Pages with pages_read_engagement — not your personal News Feed)",
        }
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0}


async def fetch_facebook_posts(limit: int = 10, ai_config: Optional[AIConfig] = None) -> List[RawPost]:
    posts, _ = await fetch_facebook_posts_with_status(ai_config=ai_config, limit=limit)
    return posts


async def fetch_instagram_posts_with_status(
    ai_config: Optional[AIConfig] = None,
    limit: int = 10,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> Tuple[List[RawPost], Dict[str, Any]]:
    token = await _resolve_meta_token_async("instagram", ai_config, user_id=user_id)
    if not token:
        return [], {"status": "needs_auth", "detail": "Connect Instagram/Meta OAuth or set META_ACCESS_TOKEN", "count": 0}
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            pages = await client.get(
                "https://graph.facebook.com/v21.0/me/accounts",
                params={"fields": "id,name,instagram_business_account{id,username}", "access_token": token},
            )
            ig_account = None
            if pages.status_code == 200:
                ig_account = next(
                    (page.get("instagram_business_account") for page in pages.json().get("data", []) if page.get("instagram_business_account")),
                    None,
                )

            if ig_account:
                ig_id = ig_account["id"]
                ig_username = ig_account.get("username") or "instagram"
                media_endpoint = f"https://graph.facebook.com/v21.0/{ig_id}/media"
            elif token.startswith("EAA"):
                page_count = len(pages.json().get("data", [])) if pages.status_code == 200 else 0
                detail = (
                    f"Connected ({page_count} Facebook Page(s) visible), but none has a linked Instagram Business/Creator account "
                    "(or instagram_basic permission wasn't granted)"
                    if pages.status_code == 200
                    else _graph_error_detail(pages, "Instagram /me/accounts")
                )
                return [], {"status": "ok" if pages.status_code == 200 else "error", "detail": detail, "count": 0}
            else:
                # Fallback for direct Instagram User access tokens
                ig_username = "instagram"
                media_endpoint = "https://graph.instagram.com/me/media"

            resp = await client.get(
                media_endpoint,
                params={"fields": "id,caption,media_type,media_url,permalink,thumbnail_url,timestamp,username", "limit": limit, "access_token": token},
            )
            if resp.status_code != 200:
                return [], {"status": "error", "detail": _graph_error_detail(resp, "Instagram Graph"), "count": 0}
            results = []
            for row in resp.json().get("data", []):
                text = (row.get("caption") or "").strip()
                if not text:
                    continue
                media_type = str(row.get("media_type") or "IMAGE").upper()
                kind = "video" if media_type == "VIDEO" else "image"
                media_url = row.get("media_url")
                media = [{"type": kind, "url": media_url, "thumbnail": row.get("thumbnail_url"), "alt": text}] if media_url else []
                uname = row.get("username") or ig_username
                results.append(
                    RawPost(
                        id=f"ig-meta-{row['id']}",
                        platform=Platform.INSTAGRAM,
                        author=uname,
                        author_handle=f"@{uname}",
                        url=row.get("permalink") or "",
                        created_at=row.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                        text=text,
                        external_urls=URL_RE.findall(text),
                        media_type=kind if media else "text",
                        metadata={"media": media} if media else {},
                    )
                )
            return results, {"status": "ok", "count": len(results)}
    except Exception as exc:
        return [], {"status": "error", "detail": str(exc), "count": 0}


async def fetch_instagram_posts(limit: int = 10, ai_config: Optional[AIConfig] = None) -> List[RawPost]:
    posts, _ = await fetch_instagram_posts_with_status(ai_config=ai_config, limit=limit)
    return posts


def parse_raw_paste_text(raw_paste: str) -> List[RawPost]:
    """
    Parse user-pasted posts separated by blank lines or `---`.
    Supports optional `[platform | @author]` prefix on the first line of each block.
    """
    blocks = [b.strip() for b in re.split(r"\n\s*---\s*\n|\n{2,}", raw_paste.strip()) if b.strip()]
    posts: List[RawPost] = []
    for idx, block in enumerate(blocks):
        platform = Platform.MANUAL
        author = "Imported Post"
        handle = "@imported"
        text = block

        header_match = re.match(r"^\[(\w+)(?:\s*\|\s*([^\]]+))?\]\s*(.+)$", block, re.S)
        if header_match:
            plat_raw = header_match.group(1).lower()
            if plat_raw in {p.value for p in Platform}:
                platform = Platform(plat_raw)
            if header_match.group(2):
                author = header_match.group(2).strip()
                handle = author if author.startswith("@") else f"@{author.lower().replace(' ', '')}"
            text = header_match.group(3).strip()

        posts.append(
            RawPost(
                id=f"paste-{idx+1}-{uuid.uuid4().hex[:6]}",
                platform=platform,
                author=author,
                author_handle=handle,
                text=text,
                external_urls=URL_RE.findall(text),
            )
        )
    return posts
