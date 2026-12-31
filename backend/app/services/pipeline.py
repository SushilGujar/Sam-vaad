from __future__ import annotations

import asyncio
import hashlib
import re
from collections import Counter
from datetime import datetime, timezone
from typing import Dict, List

from app.schemas import (
    AlternateSource,
    CommunityNote,
    FeedRequest,
    FeedResponse,
    PipelineStats,
    Platform,
    PostComment,
    ProcessedPost,
    RawPost,
    SleepingItem,
    SuppressedItem,
    TrendingTopic,
)
from app.services.blender import blend_feed_posts, build_taste_profile
from app.services.oauth import account_status
from app.services.store import (
    DEFAULT_USER_ID,
    list_bookmarks,
    list_community_notes,
    list_endorsements,
    list_fingerprint_views,
    list_followed,
    list_hidden_keys,
    list_post_views,
    list_source_rate_limits,
    list_user_posts,
    record_source_flood,
    upsert_post_fingerprints,
)
from app.services.connectors import (
    canonical_image_key,
    fetch_bluesky_posts_with_status,
    fetch_facebook_posts_with_status,
    fetch_instagram_posts_with_status,
    fetch_mastodon_posts_with_status,
    fetch_reddit_posts_with_status,
    fetch_rss_posts_with_status,
    fetch_threads_posts_with_status,
    fetch_x_posts_with_status,
    get_curated_demo_posts,
    get_global_content_sites,
    image_resolution_score,
    parse_raw_paste_text,
)
from app.services.dedup import canonicalize_text, deduplicate_posts
from app.services.fact_scorer import (
    finalize_tier,
    refine_fact_score_with_llm,
    score_factuality_deterministic,
)
from app.services.noise_filter import evaluate_noise
from app.services.translator import SUPPORTED_LANGUAGES, translate_text


def normalize_media(post: RawPost) -> tuple[str, List[Dict[str, object]]]:
    """Normalize text/image/video/audio/link attachments for rendering."""
    metadata = post.metadata or {}
    media_type = post.media_type or "text"
    media: List[Dict[str, object]] = []

    for item in metadata.get("media", []) if isinstance(metadata.get("media", []), list) else []:
        if not isinstance(item, dict):
            continue
        url = item.get("url") or item.get("src") or item.get("thumb")
        if url:
            norm_item: Dict[str, object] = {
                "type": item.get("type") or "image",
                "url": str(url),
                "thumbnail": item.get("thumbnail") or item.get("preview"),
                "alt": item.get("alt") or item.get("description") or "",
            }
            for extra_key in ("title", "description", "domain"):
                if item.get(extra_key):
                    norm_item[extra_key] = str(item[extra_key])
            if item.get("loop"):
                norm_item["loop"] = True
            media.append(norm_item)

    direct_url = metadata.get("media_url") or metadata.get("image_url") or metadata.get("video_url") or metadata.get("audio_url")
    if direct_url:
        kind = metadata.get("media_type") or media_type
        media.append({"type": kind, "url": str(direct_url), "thumbnail": metadata.get("thumbnail"), "alt": metadata.get("alt") or ""})

    if media:
        deduped_media: List[Dict[str, object]] = []
        image_slot_by_key: Dict[str, int] = {}
        seen_non_img: set[tuple[str, str]] = set()
        for item in media:
            m_type = str(item.get("type") or "image")
            m_url = str(item.get("url") or "")
            if m_type == "image":
                img_key = canonical_image_key(m_url) or m_url
                idx = image_slot_by_key.get(img_key)
                if idx is None:
                    image_slot_by_key[img_key] = len(deduped_media)
                    deduped_media.append(item)
                else:
                    prev_url = str(deduped_media[idx].get("url") or "")
                    if image_resolution_score(m_url) > image_resolution_score(prev_url):
                        deduped_media[idx] = item
            else:
                non_img_key = (m_type, m_url)
                if non_img_key not in seen_non_img:
                    seen_non_img.add(non_img_key)
                    deduped_media.append(item)
        media = deduped_media
        distinct_types = {str(item["type"]) for item in media}
        media_type = next(iter(distinct_types)) if len(distinct_types) == 1 else "mixed"

    return media_type, media


COMMON_TOPIC_STOP = {
    # Pronouns, conjunctions, prepositions, auxiliaries, common adverbs
    "about", "above", "across", "actually", "after", "again", "against", "almost", "alone",
    "along", "already", "also", "although", "always", "among", "another", "anyone", "anything",
    "anyway", "anywhere", "around", "asked", "away", "back", "badly", "basically", "because",
    "become", "becomes", "before", "being", "believe", "below", "besides", "between", "beyond",
    "both", "brief", "bringing", "brings", "called", "calls", "came", "cannot", "certain",
    "certainly", "clear", "clearly", "coming", "completely", "could", "couldn", "currently",
    "definitely", "despite", "different", "doing", "done", "down", "during", "each", "early",
    "earlier", "easily", "either", "else", "elsewhere", "enough", "entire", "especially", "even",
    "ever", "every", "everybody", "everyone", "everything", "everywhere", "exact", "exactly",
    "example", "except", "expect", "fairly", "far", "feeling", "feels", "finally", "find",
    "finds", "first", "found", "from", "full", "fully", "further", "generally", "getting",
    "given", "gives", "going", "gonna", "gotten", "great", "greatly", "happened", "happening",
    "happens", "hardly", "having", "helps", "here", "herself", "himself", "honest", "honestly",
    "however", "indeed", "instead", "interesting", "into", "itself", "just", "keeps", "keeping",
    "kinda", "knowing", "known", "knows", "large", "largely", "last", "later", "latest",
    "least", "less", "likely", "literally", "little", "local", "long", "longer", "looking",
    "looks", "mainly", "making", "makes", "many", "maybe", "means", "meant", "meanwhile",
    "merely", "might", "more", "moreover", "most", "mostly", "much", "must", "myself",
    "namely", "near", "nearly", "need", "needed", "needs", "neither", "never", "newly",
    "next", "none", "nothing", "noticed", "often", "once", "only", "onto", "other",
    "others", "otherwise", "ourselves", "outside", "over", "overall", "particular", "perhaps",
    "pretty", "previous", "previously", "probably", "putting", "quite", "rather", "really",
    "recent", "recently", "regarding", "regardless", "right", "roughly", "said", "same",
    "saying", "says", "second", "seeing", "seem", "seemed", "seems", "seen", "serious",
    "seriously", "several", "shall", "should", "shouldn", "showed", "showing", "shows",
    "simply", "since", "slightly", "small", "some", "somebody", "somehow", "someone",
    "something", "sometimes", "somewhat", "somewhere", "soon", "sort", "start", "started",
    "starting", "starts", "still", "stop", "stopped", "stops", "strongly", "such", "suddenly",
    "supposed", "sure", "surely", "taken", "takes", "taking", "telling", "tells", "than",
    "thank", "thanks", "that", "their", "theirs", "them", "themselves", "then", "there",
    "therefore", "these", "they", "thing", "things", "think", "thinking", "thinks", "third",
    "this", "those", "though", "thought", "thoughts", "three", "through", "throughout",
    "thus", "today", "together", "told", "tomorrow", "totally", "toward", "towards", "tried",
    "tries", "true", "truly", "trying", "turned", "turns", "twice", "under", "understand",
    "unless", "unlike", "until", "upon", "used", "useful", "using", "usual", "usually",
    "various", "very", "want", "wanted", "wants", "wasn", "watch", "watching", "ways",
    "weekly", "welcome", "well", "went", "were", "weren", "what", "whatever", "when",
    "whenever", "where", "whereas", "wherever", "whether", "which", "while", "whilst",
    "whole", "whom", "whose", "will", "with", "within", "without", "wonder", "wondering",
    "would", "wouldn", "writing", "written", "wrong", "wrote", "yearly", "yesterday",
    "your", "yours", "yourself", "yourselves",
    # Common everyday / generic social feed words
    "access", "account", "actually", "almost", "amazing", "announced", "answer", "anybody",
    "article", "articles", "available", "awesome", "based", "better", "billion", "break",
    "breaking", "build", "building", "built", "business", "change", "changed", "changes",
    "check", "checking", "comment", "comments", "community", "company", "companies",
    "confirm", "confirmed", "confirms", "content", "country", "couple", "crazy", "create",
    "created", "creating", "current", "daily", "data", "days", "details", "direct",
    "early", "everyone", "family", "favorite", "featured", "federal", "feel", "focus",
    "follow", "followed", "following", "friends", "future", "general", "global", "good",
    "government", "group", "groups", "guess", "happy", "hard", "health", "hello", "help",
    "helping", "high", "higher", "history", "home", "hours", "house", "https", "human",
    "humans", "image", "images", "important", "include", "includes", "including", "increase",
    "increased", "independent", "info", "information", "inside", "instead", "international",
    "issue", "issues", "items", "journal", "launch", "launched", "level", "levels", "life",
    "line", "lines", "link", "links", "list", "live", "loads", "longer", "looks", "major",
    "market", "matter", "maybe", "media", "member", "members", "message", "million",
    "minutes", "modern", "moment", "money", "month", "months", "morning", "multiple",
    "music", "national", "natural", "needed", "needs", "network", "networks", "news",
    "night", "notes", "number", "numbers", "offer", "offers", "official", "officially",
    "online", "open", "opened", "opening", "opinion", "order", "original", "page", "pages",
    "part", "parts", "people", "percent", "period", "person", "personal", "phone", "photo",
    "photos", "place", "places", "plan", "planned", "plans", "platform", "platforms",
    "please", "point", "points", "popular", "position", "possible", "post", "posted",
    "posting", "posts", "power", "present", "pressure", "price", "prices", "private",
    "problem", "problems", "process", "product", "products", "program", "project", "projects",
    "provide", "provides", "public", "publish", "published", "question", "questions",
    "quick", "quickly", "quiet", "reach", "read", "reading", "ready", "real", "reason",
    "reasons", "recent", "record", "related", "release", "released", "releases", "remain",
    "remains", "remember", "reply", "replies", "report", "reported", "reporting", "reports",
    "research", "result", "results", "return", "review", "reviews", "running", "same",
    "sample", "save", "school", "science", "search", "second", "seconds", "section",
    "security", "sense", "series", "serious", "service", "services", "session", "setting",
    "settings", "share", "shared", "sharing", "short", "shown", "shows", "simple", "single",
    "site", "sites", "situation", "small", "smart", "social", "someone", "source",
    "sources", "special", "specific", "standard", "state", "statement", "states", "status",
    "stay", "step", "steps", "store", "stories", "story", "strong", "stuff", "study",
    "studies", "subject", "support", "supporting", "supports", "system", "systems", "table",
    "talk", "talking", "team", "teams", "tech", "technology", "terms", "thank", "thanks",
    "thread", "threads", "time", "times", "title", "today", "topic", "topics", "total",
    "track", "tracking", "trade", "trend", "trends", "update", "updated", "updates",
    "user", "users", "value", "values", "version", "versions", "video", "videos", "view",
    "views", "visit", "wait", "waiting", "water", "week", "weeks", "weird", "white",
    "whole", "women", "word", "words", "work", "worked", "working", "works", "world",
    "wrong", "year", "years", "young",
}

GENERIC_HANDLE_STOP = {"@user", "@member", "@redditor", "@connected", "@threads_user", "@x", "@mastodon"}


def _extract_trending_topics(
    original_posts: List[ProcessedPost],
    max_topics: int = 12,
) -> tuple[List[TrendingTopic], List[TrendingTopic]]:
    """
    Extract two separate heatmaps from deduplicated, non-noise originals:
    1. Subject & news topics: special names, acronyms, CamelCase, proper-noun phrases, and uncommon domain words
    2. Handles & hashtags: @handles (authors, commenters & mentions) and #hashtags
    """
    subj_posts: Dict[str, set[str]] = {}
    subj_weights: Dict[str, float] = {}
    subj_scores: Dict[str, List[int]] = {}
    subj_labels: Dict[str, str] = {}

    social_posts: Dict[str, set[str]] = {}
    social_weights: Dict[str, float] = {}
    social_scores: Dict[str, List[int]] = {}
    social_labels: Dict[str, str] = {}

    def _add(
        raw_label: str,
        post_id: str,
        fact_score: int,
        weight: float,
        *,
        is_social: bool = False,
    ) -> None:
        label = raw_label.strip(".,:;!?()[]{}\"'")
        if len(label) < (2 if is_social else 3):
            return
        key = label.lower()
        clean_cmp = key.lstrip("@#")
        if clean_cmp in COMMON_TOPIC_STOP or key.startswith("http"):
            return
        posts_map = social_posts if is_social else subj_posts
        weights_map = social_weights if is_social else subj_weights
        scores_map = social_scores if is_social else subj_scores
        labels_map = social_labels if is_social else subj_labels

        seen_posts = posts_map.setdefault(key, set())
        if post_id not in seen_posts:
            seen_posts.add(post_id)
            scores_map.setdefault(key, []).append(fact_score)
            weights_map[key] = weights_map.get(key, 0.0) + weight
        prev = labels_map.get(key)
        if not prev or (label != key and prev == key):
            labels_map[key] = label

    for op in original_posts:
        text = op.translated_text or op.canonical_text or op.original_text or ""
        raw_for_tags = op.original_text or text
        if op.comments:
            text = f"{text}\n" + "\n".join((c.translated_text or c.text) for c in op.comments)
            raw_for_tags = f"{raw_for_tags}\n" + "\n".join(c.text for c in op.comments)

        # Social heatmap: author handles, comment handles, @mentions, and #hashtags
        ah = (op.author_handle or "").strip()
        if ah and ah.startswith("@") and ah.lower() not in GENERIC_HANDLE_STOP and len(ah) >= 4:
            _add(ah, op.id, op.fact_score, 1.55 if len(op.external_urls) > 0 or op.fact_score >= 60 else 1.2, is_social=True)
        for c in op.comments or []:
            ch = (c.author_handle or "").strip()
            if ch and ch.startswith("@") and ch.lower() not in GENERIC_HANDLE_STOP and len(ch) >= 4:
                _add(ch, op.id, op.fact_score, 1.35, is_social=True)
        for m in re.findall(r"(?<![A-Za-z0-9._-])@[A-Za-z][A-Za-z0-9_.-]{2,38}", raw_for_tags):
            if m.lower() not in GENERIC_HANDLE_STOP:
                _add(m, op.id, op.fact_score, 2.0, is_social=True)
        for tag in re.findall(r"(?<![A-Za-z0-9_])#[A-Za-z][A-Za-z0-9_-]{2,28}", raw_for_tags):
            if tag[1:].lower() not in COMMON_TOPIC_STOP:
                _add(tag, op.id, op.fact_score, 1.9, is_social=True)

        # Subject & news heatmap: Special multi-word Proper Names, Acronyms, CamelCase, mid-sentence Proper Nouns, uncommon words
        for phrase in re.findall(r"\b[A-Z][A-Za-z0-9-]{2,}(?:\s+(?:[A-Z][A-Za-z0-9-]{2,}|[0-9]{2,4})){1,2}\b", text):
            parts = phrase.split()
            if any(p.lower() in COMMON_TOPIC_STOP for p in parts):
                continue
            _add(phrase, op.id, op.fact_score, 2.5)

        for sp in re.findall(r"\b(?:[A-Z]{2,}[A-Za-z0-9-]*|[A-Z][a-z]+[A-Z][A-Za-z0-9-]*|[A-Z][a-zA-Z]*[0-9]+[A-Za-z0-9-]*)\b", text):
            if sp.lower() not in COMMON_TOPIC_STOP and len(sp) >= 2:
                _add(sp, op.id, op.fact_score, 2.4)

        for match in re.finditer(r"\b([A-Z][a-z]{3,})\b", text):
            word = match.group(1)
            lw = word.lower()
            if lw in COMMON_TOPIC_STOP:
                continue
            start_idx = match.start(1)
            preceding = text[:start_idx]
            is_sentence_start = start_idx == 0 or bool(re.search(r"[.!?\n]\s*$", preceding))
            if not is_sentence_start:
                _add(word, op.id, op.fact_score, 2.1)

        for uw in re.findall(r"\b[a-z][a-z0-9-]{6,}\b", text):
            if uw in COMMON_TOPIC_STOP or uw.startswith("http"):
                continue
            if uw.endswith(("ingly", "edly", "fulness")):
                continue
            weight = 1.65 if ("-" in uw or len(uw) >= 10) else 1.35
            _add(uw.capitalize(), op.id, op.fact_score, weight)

    def _finalize(
        posts_map: Dict[str, set[str]],
        weights_map: Dict[str, float],
        scores_map: Dict[str, List[int]],
        labels_map: Dict[str, str],
        *,
        dedup_phrases: bool,
    ) -> List[TrendingTopic]:
        ranked = sorted(
            posts_map.keys(),
            key=lambda k: (weights_map[k], len(posts_map[k]), sum(scores_map[k]) / len(scores_map[k])),
            reverse=True,
        )
        out: List[TrendingTopic] = []
        for k in ranked:
            label = labels_map[k]
            if dedup_phrases and " " not in label:
                if any(" " in s.topic and k in {part.lower() for part in s.topic.split()} for s in out):
                    continue
            out.append(
                TrendingTopic(
                    topic=label,
                    post_count=len(posts_map[k]),
                    avg_fact_score=round(sum(scores_map[k]) / len(scores_map[k])),
                )
            )
            if len(out) >= max_topics:
                break
        return out

    return (
        _finalize(subj_posts, subj_weights, subj_scores, subj_labels, dedup_phrases=True),
        _finalize(social_posts, social_weights, social_scores, social_labels, dedup_phrases=False),
    )


async def process_feed(
    req: FeedRequest,
    *,
    user_id: Optional[str] = DEFAULT_USER_ID,
) -> FeedResponse:
    """
    Full VerityFeed pipeline:
    1. Ingest posts from requested platforms (Meta Threads Graph API, live public feeds, demo stream, pasted items)
    2. Extract only original content & suppress exact/repost/near-duplicate clusters
    3. Filter out noisy / engagement-bait / promo-spam / slop posts
    4. Compute inbuilt Fact Score (deterministic + optional Gemini/OpenAI refinement)
    5. Natively translate retained original posts into preferred target language
    """
    ingested: List[RawPost] = []
    allowed_platforms = set(req.platforms)
    demo_ids: set[str] = set()

    if req.include_demo:
        for p in get_curated_demo_posts():
            demo_ids.add(p.id)
            if p.platform in allowed_platforms:
                ingested.append(p)

    # Merge public user-published Samvad posts and (when signed in) this user's private extension-synced posts
    for persisted_post in list_user_posts(viewer_user_id=user_id, include_private=bool(user_id)):
        if not allowed_platforms or persisted_post.platform in allowed_platforms:
            ingested.append(persisted_post)

    if req.custom_posts:
        ingested.extend(req.custom_posts)

    if req.raw_paste_text and req.raw_paste_text.strip():
        ingested.extend(parse_raw_paste_text(req.raw_paste_text))

    connector_status: Dict[str, Dict[str, object]] = {}
    connected_accounts = account_status(user_id=user_id) if user_id else {}
    def _is_conn(name: str) -> bool:
        return bool(connected_accounts.get(name, {}).get("connected"))

    if req.include_live or any(_is_conn(p) for p in ("bluesky", "mastodon", "x", "threads", "facebook", "instagram")):
        named_tasks = []
        if Platform.BLUESKY in allowed_platforms and (req.include_live or _is_conn("bluesky")):
            named_tasks.append(("bluesky", fetch_bluesky_posts_with_status(req.query, user_id=user_id)))
        if Platform.MASTODON in allowed_platforms and (req.include_live or _is_conn("mastodon")):
            named_tasks.append(("mastodon", fetch_mastodon_posts_with_status(req.query, user_id=user_id)))
        if Platform.REDDIT in allowed_platforms and req.include_live:
            named_tasks.append(("reddit", fetch_reddit_posts_with_status(req.query)))
        if Platform.RSS in allowed_platforms and req.include_live:
            named_tasks.append(("rss", fetch_rss_posts_with_status(feed_urls=req.rss_feeds)))
        if Platform.THREADS in allowed_platforms and (req.include_live or _is_conn("threads")):
            named_tasks.append(("threads", fetch_threads_posts_with_status(req.ai_config, user_id=user_id)))
        if Platform.FACEBOOK in allowed_platforms and (req.include_live or _is_conn("facebook")):
            named_tasks.append(("facebook", fetch_facebook_posts_with_status(req.ai_config, user_id=user_id)))
        if Platform.INSTAGRAM in allowed_platforms and (req.include_live or _is_conn("instagram")):
            named_tasks.append(("instagram", fetch_instagram_posts_with_status(req.ai_config, user_id=user_id)))
        if Platform.X in allowed_platforms and (req.include_live or _is_conn("x")):
            named_tasks.append(("x", fetch_x_posts_with_status(req.query, user_id=user_id)))
        if named_tasks:
            live_batches = await asyncio.gather(*(coro for _, coro in named_tasks), return_exceptions=True)
            for (name, _), outcome in zip(named_tasks, live_batches):
                if isinstance(outcome, tuple) and len(outcome) == 2:
                    batch, status_info = outcome
                    ingested.extend(batch)
                    connector_status[name] = status_info
                elif isinstance(outcome, Exception):
                    connector_status[name] = {"status": "error", "detail": str(outcome), "count": 0}

    # Optional query keyword filter across ingested items if demo/custom items present
    if req.query.strip():
        q_terms = [t.lower() for t in req.query.strip().split() if len(t) > 1]
        if q_terms:
            filtered_query = [
                p
                for p in ingested
                if any(
                    term in p.text.lower()
                    or term in p.author.lower()
                    or term in p.author_handle.lower()
                    or term in str((p.metadata or {}).get("topic") or "").lower()
                    for term in q_terms
                )
            ]
            # Keep query matches if any found; otherwise keep all if live search already matched upstream
            if filtered_query:
                ingested = filtered_query

    total_ingested = len(ingested)

    # Step 2: Original Content Extraction & Deduplication
    clusters, suppressed_duplicates = deduplicate_posts(ingested)

    # Corroboration index across canonical URLs and platform diversity
    url_corroboration: Counter = Counter()
    for cl in clusters:
        for u in cl.canonical_urls:
            url_corroboration[u] += 1

    # Step 3: Noise Filtering
    clean_clusters = []
    filtered_noise: List[SuppressedItem] = []
    noise_evals = {}

    for cl in clusters:
        post = cl.canonical_post
        eval_res = evaluate_noise(post, cl.canonical_text, strictness=req.strictness)
        if eval_res.is_noise:
            filtered_noise.append(
                SuppressedItem(
                    id=post.id,
                    platform=post.platform,
                    author=post.author,
                    url=post.url,
                    text=post.text,
                    reason=eval_res.reason,
                    category="noise",
                    noise_flags=eval_res.flags,
                    signal_score=eval_res.signal_score,
                )
            )
        else:
            clean_clusters.append(cl)
            noise_evals[post.id] = eval_res

    # Step 3.5: Sleep already-viewed posts (by post_id OR canonical content fingerprint)
    # whose natural-log sleep window hasn't expired, and retire already-viewed static demo posts
    # once real live feeds are flowing.
    fp_pairs: List[tuple[str, str]] = []
    cluster_fps: Dict[str, str] = {}
    for cl in clean_clusters:
        fp_src = (
            cl.canonical_urls[0]
            if cl.canonical_urls
            else (cl.canonical_text or "").strip().lower()
        )
        fp = hashlib.sha256(fp_src.encode("utf-8")).hexdigest()[:16] if fp_src else ""
        if fp:
            cluster_fps[cl.canonical_post.id] = fp
            for mid in cl.member_ids or [cl.canonical_post.id]:
                fp_pairs.append((mid, fp))
    upsert_post_fingerprints(fp_pairs)

    live_posts_count = sum(int(info.get("count") or 0) for info in connector_status.values())
    if user_id:
        hidden_ids, hidden_fps = list_hidden_keys(user_id=user_id)
        views_map = list_post_views(user_id=user_id)
        fp_views_map = list_fingerprint_views(user_id=user_id)
    else:
        hidden_ids, hidden_fps = set(), set()
        views_map = {}
        fp_views_map = {}
    now_utc = datetime.now(timezone.utc)
    awake_clusters = []
    sleeping_posts: List[SleepingItem] = []

    for cl in clean_clusters:
        post = cl.canonical_post
        fp = cluster_fps.get(post.id, "")
        if (
            post.id in hidden_ids
            or any(mid in hidden_ids for mid in cl.member_ids)
            or (fp and fp in hidden_fps)
        ):
            continue
        view_info = views_map.get(post.id) or (fp_views_map.get(fp) if fp else None)
        if view_info and view_info.get("sleep_until"):
            try:
                sleep_dt = datetime.fromisoformat(str(view_info["sleep_until"]).replace("Z", "+00:00"))
                remaining = int((sleep_dt - now_utc).total_seconds())
                if remaining > 0:
                    sleeping_posts.append(
                        SleepingItem(
                            id=post.id,
                            platform=post.platform,
                            author=post.author,
                            url=post.url,
                            text=cl.canonical_text,
                            view_sessions=int(view_info["view_sessions"]),
                            sleep_seconds=int(view_info["sleep_seconds"]),
                            sleep_until=str(view_info["sleep_until"]),
                            remaining_seconds=remaining,
                        )
                    )
                    continue
            except Exception:
                pass
        if (
            post.id in demo_ids
            and live_posts_count > 0
            and view_info
            and int(view_info.get("view_sessions") or 0) >= 1
        ):
            continue
        awake_clusters.append(cl)

    # Step 4 & 5: Fact Scoring + Native Translation concurrently for retained awake original posts
    translation_engines = set()
    fact_engines = set()
    bookmarked_ids = set(list_bookmarks(user_id=user_id)) if user_id else set()
    followed_handles = set(list_followed(user_id=user_id)) if user_id else set()
    endorsements_map = list_endorsements()
    notes_map = list_community_notes()

    async def _enrich_cluster(cl) -> ProcessedPost | None:
        post = cl.canonical_post
        corrob = sum(max(0, url_corroboration[u] - 1) for u in cl.canonical_urls)
        score, tier, summary, claims, breakdown = score_factuality_deterministic(
            post=post,
            canonical_text=cl.canonical_text,
            canonical_urls=cl.canonical_urls,
            corroboration_count=corrob,
        )
        fact_engine = "citation-heuristic"
        fact_grounded = False
        grounded_sources: List[Dict[str, str]] = []

        llm_refined = await refine_fact_score_with_llm(
            text=cl.canonical_text,
            base_score=score,
            base_claims=claims,
            ai_config=req.ai_config,
        )
        if llm_refined is not None:
            score, summary, claims, fact_engine, fact_grounded, grounded_sources = llm_refined
            tier = finalize_tier(score, grounded=fact_grounded)

        if score < req.min_fact_score:
            return None

        translated_text, detected_lang, is_translated, tr_engine = await translate_text(
            text=cl.canonical_text,
            target_language=req.target_language,
            source_language=post.language,
            ai_config=req.ai_config,
        )

        if not is_translated:
            translated_text = post.text

        fact_engines.add(fact_engine)
        translation_engines.add(tr_engine)
        ne = noise_evals[post.id]
        normalized_media_type, normalized_media = normalize_media(post)

        raw_notes = notes_map.get(post.id, [])
        community_notes = [CommunityNote(**n) for n in raw_notes]
        view_info = views_map.get(post.id, {})

        async def _translate_comment(c: PostComment) -> PostComment:
            c_tr, c_src, c_is_tr, _ = await translate_text(
                text=c.text,
                target_language=req.target_language,
                source_language=c.detected_language,
                ai_config=req.ai_config,
            )
            return c.model_copy(
                update={
                    "translated_text": c_tr if c_is_tr else c.text,
                    "detected_language": c_src,
                    "is_translated": c_is_tr,
                }
            )

        translated_comments: List[PostComment] = []
        if post.comments:
            translated_comments = list(
                await asyncio.gather(*[_translate_comment(c) for c in post.comments[:6]])
            )

        async def _build_alt(alt_tuple: tuple) -> Optional[AlternateSource]:
            ap, reason_str, sim = alt_tuple
            raw_snippet = (canonicalize_text(ap.text) or ap.text or "").strip()[:320]
            if not raw_snippet:
                return None
            tr_snippet, _, did_tr, _ = await translate_text(
                text=raw_snippet,
                target_language=req.target_language,
                source_language=ap.language,
                ai_config=req.ai_config,
            )
            return AlternateSource(
                id=ap.id,
                platform=ap.platform,
                author=ap.author,
                author_handle=ap.author_handle,
                url=ap.url,
                text=tr_snippet if did_tr else raw_snippet,
                reason=reason_str,
                similarity_score=sim,
            )

        seen_alt_keys: set[tuple[str, str]] = {
            (post.platform.value, (post.author_handle or post.author).strip().lower())
        }
        unique_alt_tuples = []
        for alt_tuple in getattr(cl, "alternate_posts", []):
            ap = alt_tuple[0]
            alt_key = (ap.platform.value, (ap.author_handle or ap.author).strip().lower())
            if alt_key in seen_alt_keys:
                continue
            seen_alt_keys.add(alt_key)
            unique_alt_tuples.append(alt_tuple)
            if len(unique_alt_tuples) >= 6:
                break
        alt_results = (
            await asyncio.gather(*[_build_alt(t) for t in unique_alt_tuples])
            if unique_alt_tuples
            else []
        )
        alternate_sources = [a for a in alt_results if a is not None]

        return ProcessedPost(
            id=post.id,
            platform=post.platform,
            author=post.author,
            author_handle=post.author_handle,
            url=post.url,
            created_at=post.created_at,
            original_text=post.text,
            canonical_text=cl.canonical_text,
            detected_language=detected_lang,
            target_language=req.target_language,
            translated_text=translated_text,
            is_translated=is_translated,
            translation_engine=tr_engine,
            originality_status="original",
            quoted_text=post.quoted_text,
            duplicate_count=cl.duplicate_count,
            suppressed_platforms=sorted(cl.suppressed_platforms),
            suppressed_reasons=cl.suppressed_reasons,
            alternate_sources=alternate_sources,
            signal_score=ne.signal_score,
            noise_flags=ne.flags,
            fact_score=score,
            fact_tier=tier,
            fact_engine=fact_engine,
            fact_summary=summary,
            fact_grounded=fact_grounded,
            grounded_sources=grounded_sources,
            claims=claims,
            fact_breakdown=breakdown,
            external_urls=cl.canonical_urls,
            engagement={
                "likes": post.likes,
                "reposts": post.reposts,
                "replies": post.replies,
                "views": int(post.views or 0),
            },
            media_type=normalized_media_type,
            media=normalized_media,
            bookmarked=post.id in bookmarked_ids,
            followed_author=(post.author_handle in followed_handles),
            endorsements=endorsements_map.get(post.id, 0),
            view_sessions=int(view_info.get("view_sessions", 0) or 0),
            topic=(post.metadata.get("topic") or None) if isinstance(post.metadata, dict) else None,
            notes_policy=(post.metadata.get("notes_policy") or None) if isinstance(post.metadata, dict) else None,
            community_notes=community_notes,
            comments=translated_comments,
        )

    enriched_raw = await asyncio.gather(*[_enrich_cluster(cl) for cl in awake_clusters])
    original_posts = [p for p in enriched_raw if p is not None]
    now_dt = datetime.now(timezone.utc)

    def _post_sort_key(p: ProcessedPost) -> tuple[float, int, int]:
        recency = 0.0
        try:
            dt = datetime.fromisoformat(str(p.created_at).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_hours = max(0.0, (now_dt - dt).total_seconds() / 3600.0)
            recency = max(0.0, 90.0 - age_hours * 4.0)
        except Exception:
            recency = 0.0
        return (recency + p.fact_score * 0.65, p.fact_score, p.signal_score)

    original_posts.sort(key=_post_sort_key, reverse=True)

    # Step 6: Per-author/source flood limiting — ONLY enforced when explicitly opted-in
    # (`req.flood_limit is True`) or unspecified in legacy direct callers (`req.flood_limit is None`),
    # never capping subscribed SDK/curated/verified sources without user or admin opt-in.
    if req.flood_limit is False:
        throttled_posts = list(original_posts)
    else:
        FLOOD_BURST_CAP = 3
        SOFT_SOURCE_CAP = 3
        FOLLOWED_BURST_CAP = 4
        curated_rss_names = {s["name"].strip().lower() for s in get_global_content_sites()} | {
            "bbc news",
            "the washington post",
        }

        def _source_key(p: ProcessedPost) -> str:
            ident = (p.author_handle or p.author or p.platform.value).strip().lower()
            return f"{p.platform.value}:{ident}"

        def _raw_is_soft_capped(raw_p: RawPost) -> bool:
            meta = raw_p.metadata or {}
            if meta.get("sdk_connector_id"):
                return True
            if raw_p.platform == Platform.FACEBOOK:
                return True
            if raw_p.author_verified:
                return True
            if raw_p.platform == Platform.RSS and (raw_p.author or "").strip().lower() in curated_rss_names:
                return True
            return False

        soft_capped_post_ids = {
            cl.canonical_post.id for cl in awake_clusters if _raw_is_soft_capped(cl.canonical_post)
        }

        def _fmt_timeout(seconds: int) -> str:
            if seconds >= 3600:
                hrs = max(1, round(seconds / 3600))
                return f"{hrs}h"
            mins = max(1, round(seconds / 60))
            return f"{mins}m"

        rate_limits = list_source_rate_limits()
        by_source: Dict[str, List[ProcessedPost]] = {}
        for p in original_posts:
            by_source.setdefault(_source_key(p), []).append(p)

        # Identify active timeouts and new flood bursts
        source_allowed_quota: Dict[str, int] = {}
        source_reason_map: Dict[str, str] = {}

        for src_key, group in by_source.items():
            sample = group[0]
            if sample.platform == Platform.MANUAL:
                source_allowed_quota[src_key] = len(group)
                continue
            if sample.followed_author:
                source_allowed_quota[src_key] = FOLLOWED_BURST_CAP
                if len(group) > FOLLOWED_BURST_CAP:
                    source_reason_map[src_key] = f"burst cap ({FOLLOWED_BURST_CAP} per refresh)"
                continue
            if any(p.id in soft_capped_post_ids for p in group):
                if req.flood_limit is None:
                    soft_cap = 4 if sample.platform == Platform.FACEBOOK else SOFT_SOURCE_CAP
                    source_allowed_quota[src_key] = soft_cap
                    if len(group) > soft_cap:
                        source_reason_map[src_key] = f"per-refresh cap ({soft_cap} per refresh)"
                else:
                    source_allowed_quota[src_key] = len(group)
                continue

            rl = rate_limits.get(src_key)
            active_remaining = 0
            if rl and rl.get("cooldown_until"):
                try:
                    cd_dt = datetime.fromisoformat(str(rl["cooldown_until"]).replace("Z", "+00:00"))
                    if cd_dt.tzinfo is None:
                        cd_dt = cd_dt.replace(tzinfo=timezone.utc)
                    active_remaining = int((cd_dt - now_dt).total_seconds())
                except Exception:
                    active_remaining = 0

            if active_remaining > 0:
                record_source_flood(src_key, suppressed_count=len(group), now=now_dt)
                strikes = int(rl.get("strikes", 1))
                source_allowed_quota[src_key] = 0
                source_reason_map[src_key] = (
                    f"flood timeout active (strike {strikes} · {_fmt_timeout(active_remaining)} remaining)"
                )
            elif len(group) > FLOOD_BURST_CAP:
                excess = len(group) - 1
                info = record_source_flood(src_key, suppressed_count=excess, now=now_dt)
                source_allowed_quota[src_key] = 1
                source_reason_map[src_key] = (
                    f"flood rate-limited (strike {info['strikes']} · {_fmt_timeout(info['timeout_seconds'])} timeout)"
                )
            else:
                source_allowed_quota[src_key] = FLOOD_BURST_CAP

        throttled_posts: List[ProcessedPost] = []
        source_used: Dict[str, int] = {}
        for p in original_posts:
            src_key = _source_key(p)
            used = source_used.get(src_key, 0)
            quota = source_allowed_quota.get(src_key, FLOOD_BURST_CAP)
            if p.bookmarked or used < quota:
                throttled_posts.append(p)
                source_used[src_key] = used + 1
            else:
                reason_txt = source_reason_map.get(src_key, "source flood rate limit")
                filtered_noise.append(
                    SuppressedItem(
                        id=p.id,
                        platform=p.platform,
                        author=p.author,
                        url=p.url,
                        text=p.original_text,
                        category="noise",
                        reason=f"Flood limited ({reason_txt})",
                        signal_score=p.signal_score,
                    )
                )

    # Step 7: Per-platform normalized diversity & serendipity blend (MMR across platform, author, domain, topic, format)
    taste_profile = build_taste_profile(
        original_posts,
        bookmarked_ids=bookmarked_ids,
        endorsements_map=endorsements_map,
        followed_handles=followed_handles,
        hidden_ids=hidden_ids,
    )
    original_posts = blend_feed_posts(
        throttled_posts,
        now_dt=now_dt,
        taste=taste_profile,
        serendipity_every=4,
    )

    # Anti-bot trending heatmaps extracted solely from deduplicated, non-noise originals:
    # 1. Subject & news (special names, proper nouns, uncommon words)
    # 2. Handles & hashtags (@handles & #hashtags)
    trending_topics, trending_handles_tags = _extract_trending_topics(original_posts)

    avg_fact = (
        round(sum(p.fact_score for p in original_posts) / len(original_posts), 1)
        if original_posts
        else 0.0
    )
    translated_count = sum(1 for p in original_posts if p.is_translated)
    platforms_rep = sorted({p.platform.value for p in original_posts})

    stats = PipelineStats(
        total_ingested=total_ingested,
        original_kept=len(original_posts),
        duplicates_removed=len(suppressed_duplicates),
        noise_filtered=len(filtered_noise),
        sleeping_count=len(sleeping_posts),
        translated_count=translated_count,
        avg_fact_score=avg_fact,
        platforms_represented=platforms_rep,
    )

    engines_used: Dict[str, str] = {
        "fact_scorer": ", ".join(sorted(fact_engines)) or "verity-heuristic-v1",
        "translator": ", ".join(sorted(translation_engines)) or "native-passthrough",
        "deduplicator": "simhash64+jaccard3+canonical-url",
        "noise_filter": f"signal-classifier ({req.strictness.value})",
    }

    return FeedResponse(
        original_posts=original_posts,
        suppressed_duplicates=suppressed_duplicates,
        filtered_noise=filtered_noise,
        sleeping_posts=sleeping_posts,
        stats=stats,
        engines_used=engines_used,
        trending_topics=trending_topics,
        trending_handles_tags=trending_handles_tags,
        connector_status=connector_status,
    )
