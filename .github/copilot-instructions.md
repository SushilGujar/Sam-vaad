# Samvad iOS Workspace Instructions

- Use native SwiftUI for the iOS app.
- Target iOS 17 or later unless the Xcode project specifies otherwise.
- Keep API calls in `ios/Samvad/Services` using `URLSession`.
- Decode the existing FastAPI `FeedResponse`, `ProcessedPost`, and `TranslateResponse` JSON models.
- Use HTTPS for production and keep OAuth secrets in the backend, never in the app.
- Prefer async/await, `Sendable` models, accessibility labels, and cached remote images.
- Do not commit signing identities, API keys, or user OAuth tokens.
- Build and test through Xcode before suggesting launch steps.
