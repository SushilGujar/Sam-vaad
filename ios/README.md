# Samvad iOS

Native SwiftUI client for the Samvad social feed backend.

## Development

1. Start the backend over HTTPS on port 8000.
2. Open `ios/Samvad.xcodeproj` in Xcode.
3. Select an iOS 17+ simulator and run.
4. Set the API URL in Profile & Settings if it differs from `https://localhost:8000`.

## Production

- Deploy the FastAPI backend behind HTTPS with a real domain.
- Set `samvad_api_url` to the production HTTPS origin.
- Keep OAuth app secrets and access tokens only in the backend.
- Configure Sign in with Apple, App Store signing, privacy manifests, and push notifications before submission.
- Replace the placeholder app icon and register a unique bundle ID.
