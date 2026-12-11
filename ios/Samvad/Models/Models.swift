import Foundation

struct FeedRequest: Codable {
    var query: String = ""
    var platforms: [String] = ["threads", "instagram", "facebook", "x", "bluesky", "mastodon", "reddit"]
    var target_language: String = "hi"
    var strictness: String = "balanced"
    var min_fact_score: Int = 20
    var include_live: Bool = false
    var include_demo: Bool = true
}

struct FeedResponse: Codable {
    let original_posts: [ProcessedPost]
    let stats: PipelineStats
}

struct PipelineStats: Codable {
    let original_kept: Int
    let duplicates_removed: Int
    let noise_filtered: Int
}

struct ProcessedPost: Codable, Identifiable {
    let id: String
    let platform: String
    let author: String
    let author_handle: String
    let url: String
    let created_at: String
    let original_text: String
    let canonical_text: String
    let detected_language: String
    let target_language: String
    let translated_text: String
    let is_translated: Bool
    let fact_score: Int
    let fact_summary: String
    let signal_score: Int
    let engagement: [String: Int]
    let media_type: String
    let media: [MediaItem]
}

struct MediaItem: Codable, Identifiable {
    var id: String { url }
    let type: String
    let url: String
    let thumbnail: String?
    let alt: String?
}

struct TranslateResponse: Codable {
    let translated_text: String
    let detected_language: String
    let target_language: String
    let is_translated: Bool
    let engine: String
}
