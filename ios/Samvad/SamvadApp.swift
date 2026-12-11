import SwiftUI

@main
struct SamvadApp: App {
    @StateObject private var store = SamvadStore()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(store)
        }
    }
}
