from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class Platform(str, Enum):
    THREADS = "threads"
    INSTAGRAM = "instagram"
    FACEBOOK = "facebook"
    X = "x"
    BLUESKY = "bluesky"
    MASTODON = "mastodon"
    REDDIT = "reddit"
    RSS = "rss"
    TIKTOK = "tiktok"
    MANUAL = "manual"


class Strictness(str, Enum):
    RELAXED = "relaxed"
    BALANCED = "balanced"
    STRICT = "strict"


class PostComment(BaseModel):
    id: str
    author: str
    author_handle: str = ""
    text: str
    translated_text: Optional[str] = None
    detected_language: Optional[str] = None
    is_translated: bool = False
    url: str = ""
    created_at: str = ""
    likes: int = 0


class RawPost(BaseModel):
    id: str
    platform: Platform
    author: str
    author_handle: str = ""
    author_followers: int = 0
    author_verified: bool = False
    text: str
    url: str = ""
    created_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    language: Optional[str] = None
    is_repost: bool = False
    reposted_from: Optional[str] = None
    quoted_text: Optional[str] = None
    external_urls: List[str] = Field(default_factory=list)
    likes: int = 0
    reposts: int = 0
    replies: int = 0
    views: int = 0
    media_type: str = "text"
    metadata: Dict[str, Any] = Field(default_factory=dict)
    comments: List[PostComment] = Field(default_factory=list)


class FactBreakdown(BaseModel):
    source_credibility: int
    citation_support: int
    claim_specificity: int
    corroboration_bonus: int
    sensationalism_penalty: int


class CommunityNote(BaseModel):
    id: str
    post_id: str
    author: str
    note_text: str
    source_url: str = ""
    helpful_count: int = 1
    created_at: str


class TrendingTopic(BaseModel):
    topic: str
    post_count: int
    avg_fact_score: int


class AlternateSource(BaseModel):
    id: str
    platform: Platform
    author: str
    author_handle: str = ""
    url: str = ""
    text: str
    reason: str = ""
    similarity_score: float = 0.0


class ProcessedPost(BaseModel):
    id: str
    platform: Platform
    author: str
    author_handle: str
    url: str
    created_at: str
    original_text: str
    canonical_text: str
    detected_language: str
    target_language: str
    translated_text: str
    is_translated: bool
    translation_engine: str
    originality_status: str  # "original" | "duplicate" | "repost"
    quoted_text: Optional[str] = None
    duplicate_of_id: Optional[str] = None
    duplicate_count: int = 0
    suppressed_platforms: List[str] = Field(default_factory=list)
    suppressed_reasons: List[str] = Field(default_factory=list)
    alternate_sources: List[AlternateSource] = Field(default_factory=list)
    signal_score: int
    noise_flags: List[str] = Field(default_factory=list)
    fact_score: int
    fact_tier: str
    fact_engine: str
    fact_summary: str
    fact_grounded: bool = False
    grounded_sources: List[Dict[str, str]] = Field(default_factory=list)
    claims: List[str] = Field(default_factory=list)
    fact_breakdown: FactBreakdown
    external_urls: List[str] = Field(default_factory=list)
    engagement: Dict[str, int] = Field(default_factory=dict)
    media_type: str = "text"
    media: List[Dict[str, Any]] = Field(default_factory=list)
    bookmarked: bool = False
    followed_author: bool = False
    endorsements: int = 0
    view_sessions: int = 0
    topic: Optional[str] = None
    notes_policy: Optional[str] = None
    community_notes: List[CommunityNote] = Field(default_factory=list)
    comments: List[PostComment] = Field(default_factory=list)


class SleepingItem(BaseModel):
    id: str
    platform: Platform
    author: str
    url: str
    text: str
    view_sessions: int
    sleep_seconds: int
    sleep_until: str
    remaining_seconds: int


class SuppressedItem(BaseModel):
    id: str
    platform: Platform
    author: str
    url: str
    text: str
    reason: str
    category: str  # "duplicate" | "noise"
    duplicate_of_id: Optional[str] = None
    similarity_score: float = 0.0
    noise_flags: List[str] = Field(default_factory=list)
    signal_score: int = 0


class PipelineStats(BaseModel):
    total_ingested: int
    original_kept: int
    duplicates_removed: int
    noise_filtered: int
    sleeping_count: int = 0
    translated_count: int
    avg_fact_score: float
    platforms_represented: List[str]


class AIConfig(BaseModel):
    gemini_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    xai_api_key: Optional[str] = None
    google_translate_api_key: Optional[str] = None
    meta_access_token: Optional[str] = None


class FeedRequest(BaseModel):
    query: str = ""
    platforms: List[Platform] = Field(
        default_factory=lambda: [
            Platform.THREADS,
            Platform.INSTAGRAM,
            Platform.FACEBOOK,
            Platform.X,
            Platform.BLUESKY,
            Platform.MASTODON,
            Platform.REDDIT,
            Platform.RSS,
            Platform.TIKTOK,
            Platform.MANUAL,
        ]
    )
    target_language: str = "en"
    strictness: Strictness = Strictness.BALANCED
    min_fact_score: int = 0
    flood_limit: Optional[bool] = None
    include_live: bool = False
    include_demo: bool = True
    rss_feeds: Optional[List[str]] = None
    custom_posts: List[RawPost] = Field(default_factory=list)
    raw_paste_text: Optional[str] = None
    ai_config: Optional[AIConfig] = None


class FeedResponse(BaseModel):
    original_posts: List[ProcessedPost]
    suppressed_duplicates: List[SuppressedItem]
    filtered_noise: List[SuppressedItem]
    sleeping_posts: List[SleepingItem] = Field(default_factory=list)
    stats: PipelineStats
    engines_used: Dict[str, str]
    trending_topics: List[TrendingTopic] = Field(default_factory=list)
    trending_handles_tags: List[TrendingTopic] = Field(default_factory=list)
    connector_status: Dict[str, Dict[str, Any]] = Field(default_factory=dict)


class ViewPostRequest(BaseModel):
    session_id: str


class ComposeRequest(BaseModel):
    author: str = "Samvad Member"
    author_handle: str = "@member"
    headline: Optional[str] = None
    topic: Optional[str] = None
    text: str
    source_url: Optional[str] = None
    quoted_text: Optional[str] = None
    image_url: Optional[str] = None
    images: List[str] = Field(default_factory=list)
    thread_parts: List[str] = Field(default_factory=list)
    language: Optional[str] = None
    notes_policy: Optional[str] = None
    target_language: str = "en"


class CommunityNoteRequest(BaseModel):
    author: str = "Community Reviewer"
    note_text: str
    source_url: str = ""


class FollowRequest(BaseModel):
    author_handle: str


class TranslateRequest(BaseModel):
    text: str
    source_language: Optional[str] = None
    target_language: str = "en"
    ai_config: Optional[AIConfig] = None


class TranslateResponse(BaseModel):
    original_text: str
    translated_text: str
    detected_language: str
    target_language: str
    is_translated: bool
    engine: str


class ArticleExtractRequest(BaseModel):
    url: str
    target_language: str = "en"
    ai_config: Optional[AIConfig] = None


class ArticleExtractResponse(BaseModel):
    url: str
    title: str
    translated_title: str
    site_name: str
    byline: Optional[str] = None
    published_at: Optional[str] = None
    lead_image: Optional[str] = None
    paragraphs: List[str] = Field(default_factory=list)
    translated_paragraphs: List[str] = Field(default_factory=list)
    word_count: int = 0
    reading_minutes: int = 1
    detected_language: str = "en"
    target_language: str = "en"
    is_translated: bool = False
    translation_engine: str = "native-passthrough"


class DigestRequest(BaseModel):
    posts: List[Dict[str, Any]] = Field(default_factory=list)
    stats: Dict[str, Any] = Field(default_factory=dict)
    target_language: str = "en"
    ai_config: Optional[AIConfig] = None


class DigestItem(BaseModel):
    post_id: str
    author: str
    platform: str
    fact_score: int
    corroborated_sources: int = 1
    title: str
    takeaway: str = ""
    url: str = ""


class DigestSection(BaseModel):
    beat: str
    items: List[DigestItem] = Field(default_factory=list)


class DigestResponse(BaseModel):
    headline: str
    summary: str
    sections: List[DigestSection] = Field(default_factory=list)
    total_stories: int = 0
    corroborated_count: int = 0
    target_language: str = "en"


class ConnectorFetchRequest(BaseModel):
    url: str


class ConnectorFetchResponse(BaseModel):
    url: str
    content_type: str = ""
    body: str


class ConnectorResolveRequest(BaseModel):
    input: str
    kind: str = "auto"


class ConnectorResolveResponse(BaseModel):
    feed_url: str
    title: str
    kind: str
    site_url: str = ""
