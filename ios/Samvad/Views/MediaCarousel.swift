import SwiftUI

struct MediaCarousel: View {
    let items: [MediaItem]

    var body: some View {
        if !items.isEmpty {
            TabView {
                ForEach(items) { item in
                    AsyncImage(url: URL(string: item.url)) { phase in
                        switch phase {
                        case .empty:
                            ProgressView()
                        case .success(let image):
                            image.resizable().scaledToFill()
                        case .failure:
                            Image(systemName: "photo.badge.exclamationmark")
                        @unknown default:
                            EmptyView()
                        }
                    }
                    .frame(height: 220)
                    .clipped()
                }
            }
            .frame(height: 220)
            .tabViewStyle(.page(indexDisplayMode: .automatic))
            .clipShape(RoundedRectangle(cornerRadius: 14))
        }
    }
}
