import SwiftUI

struct ContentView: View {
    @EnvironmentObject private var store: SamvadStore
    @State private var showProfile = false

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(spacing: 12) {
                    if let errorMessage = store.errorMessage {
                        Text(errorMessage)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }

                    ForEach(store.posts) { post in
                        PostCard(post: post)
                    }
                }
                .padding()
            }
            .navigationTitle("Samvad")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button { showProfile = true } label: {
                        Image(systemName: "person.crop.circle.fill")
                    }
                }
            }
            .refreshable { await store.loadFeed() }
            .sheet(isPresented: $showProfile) { ProfileView() }
            .task { await store.loadFeed() }
        }
    }
}
