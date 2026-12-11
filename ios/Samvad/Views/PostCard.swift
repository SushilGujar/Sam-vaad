import SwiftUI

struct PostCard: View {
    let post: ProcessedPost
    @EnvironmentObject private var store: SamvadStore
    @State private var showOriginal = false
    @State private var targetLanguage = "hi"
    @State private var translatedText: String = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            MediaCarousel(items: post.media)
            translatedContent
            originalLink
            originalContent
        }
        .padding()
        .background(.regularMaterial)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 18).stroke(.quaternary, lineWidth: 1))
        .task { translatedText = post.translated_text }
        .onChange(of: targetLanguage) { _, newValue in
            Task {
                if let translated = await store.translate(post, to: newValue) {
                    translatedText = translated
                }
            }
        }
    }

    private var header: some View {
        HStack(alignment: .top) {
            PlatformBadge(platform: post.platform)
            VStack(alignment: .leading, spacing: 3) {
                Text(post.author).font(.headline)
                if let views = post.engagement["views"] {
                    Text("\(views) views")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            Spacer()
            languageMenu
        }
    }

    private var languageMenu: some View {
        Menu {
            ForEach(["en", "hi", "mr", "es", "fr", "ar", "bn", "pt", "de", "ja", "zh-CN", "ta", "te"], id: \.self) { code in
                Button(languageName(code)) { targetLanguage = code }
            }
        } label: {
            Label(post.detected_language.uppercased(), systemImage: "globe")
                .font(.caption.bold())
                .onTapGesture { showOriginal.toggle() }
        }
    }

    private var translatedContent: some View {
        Text(translatedText.isEmpty ? post.translated_text : translatedText)
            .textSelection(.enabled)
    }

    private var originalLink: some View {
        HStack(spacing: 10) {
            Button {
                withAnimation(.easeInOut(duration: 0.15)) {
                    showOriginal.toggle()
                }
            } label: {
                Label("★ Original", systemImage: showOriginal ? "eye.slash" : "eye")
                    .font(.caption.bold())
            }

            if let postURL = URL(string: post.url), !post.url.isEmpty {
                Link(destination: postURL) {
                    Image(systemName: "arrow.up.right")
                }
                .labelStyle(.iconOnly)
            }
            Spacer()
        }
    }

    @ViewBuilder
    private var originalContent: some View {
        if showOriginal {
            Text(post.original_text)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .textSelection(.enabled)
        }
    }

    private func languageName(_ code: String) -> String {
        Locale.current.localizedString(forLanguageCode: code) ?? code.uppercased()
    }
}

struct PlatformBadge: View {
    let platform: String

    var body: some View {
        Text(initial)
            .font(.caption.bold())
            .foregroundStyle(.white)
            .frame(width: 34, height: 34)
            .background(color)
            .clipShape(Circle())
    }

    private var initial: String { String(platform.prefix(1)).uppercased() }
    private var color: Color {
        switch platform {
        case "x": return .black
        case "instagram": return .pink
        case "facebook": return .blue
        case "threads": return .primary
        case "reddit": return .orange
        case "bluesky": return .cyan
        default: return .indigo
        }
    }
}
