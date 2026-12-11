import Foundation

@MainActor
final class SamvadStore: ObservableObject {
    @Published var posts: [ProcessedPost] = []
    @Published var isLoading = false
    @Published var errorMessage: String?

    private let api = SamvadAPIClient()

    func loadFeed() async {
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            var request = FeedRequest()
            request.target_language = UserDefaults.standard.string(forKey: "samvad_target_language") ?? "hi"
            posts = try await api.processFeed(request)
                .original_posts
                .filter { $0.signal_score >= 52 && $0.fact_score >= 20 }
                .sorted { hotness(for: $0) > hotness(for: $1) }
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    func translate(_ post: ProcessedPost, to language: String) async -> String? {
        do {
            let response = try await api.translate(text: post.canonical_text, source: post.detected_language, target: language)
            return response.translated_text
        } catch {
            errorMessage = error.localizedDescription
            return nil
        }
    }

    private func hotness(for post: ProcessedPost) -> Double {
        let views = Double(post.engagement["views"] ?? post.engagement["likes"] ?? 0)
        let age = 12.0
        let decay = 1.0 / pow(1.0 + age / 36.0, 1.18)
        return log10(views + 1.0) * decay * 100.0
    }
}

final class SamvadAPIClient {
    var baseURL: URL {
        URL(string: UserDefaults.standard.string(forKey: "samvad_api_url") ?? "https://localhost:8000")!
    }

    func processFeed(_ request: FeedRequest) async throws -> FeedResponse {
        let url = baseURL.appendingPathComponent("api/feed/process")
        var urlRequest = URLRequest(url: url)
        urlRequest.httpMethod = "POST"
        urlRequest.setValue("application/json", forHTTPHeaderField: "Content-Type")
        urlRequest.httpBody = try JSONEncoder().encode(request)
        return try await decode(urlRequest, type: FeedResponse.self)
    }

    func translate(text: String, source: String, target: String) async throws -> TranslateResponse {
        let url = baseURL.appendingPathComponent("api/translate")
        var urlRequest = URLRequest(url: url)
        urlRequest.httpMethod = "POST"
        urlRequest.setValue("application/json", forHTTPHeaderField: "Content-Type")
        urlRequest.httpBody = try JSONSerialization.data(withJSONObject: ["text": text, "source_language": source, "target_language": target])
        return try await decode(urlRequest, type: TranslateResponse.self)
    }

    private func decode<T: Decodable>(_ request: URLRequest, type: T.Type) async throws -> T {
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            throw URLError(.badServerResponse)
        }
        return try JSONDecoder().decode(type, from: data)
    }
}
