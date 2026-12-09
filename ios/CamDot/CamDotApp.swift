import SwiftUI

@main
struct CamDotApp: App {
    @StateObject private var library = DownloadLibrary()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(library)
                .tint(CamDotTheme.accent)
        }
    }
}
