import SwiftUI

struct ProfileView: View {
    @EnvironmentObject private var store: SamvadStore
    @Environment(\.dismiss) private var dismiss
    @AppStorage("samvad_api_url") private var apiURL = "https://localhost:8000"
    @AppStorage("samvad_target_language") private var targetLanguage = "hi"

    var body: some View {
        NavigationStack {
            Form {
                Section("Backend") {
                    TextField("Samvad API URL", text: $apiURL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }

                Section("Preferred Language") {
                    Picker("Language", selection: $targetLanguage) {
                        Text("Hindi").tag("hi")
                        Text("Marathi").tag("mr")
                        Text("English").tag("en")
                        Text("Spanish").tag("es")
                        Text("French").tag("fr")
                        Text("Arabic").tag("ar")
                        Text("Bengali").tag("bn")
                        Text("Tamil").tag("ta")
                        Text("Telugu").tag("te")
                    }
                }

                Section("Connected Accounts") {
                    Text("X, Facebook, Threads, and Instagram connections are managed by OAuth through the Samvad backend.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Profile & Settings")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") {
                        dismiss()
                        Task { await store.loadFeed() }
                    }
                }
            }
        }
    }
}
