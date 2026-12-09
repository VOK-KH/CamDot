import SwiftUI

struct RootView: View {
    var body: some View {
        TabView {
            DownloadTab()
                .tabItem { Label("Download", systemImage: "arrow.down.circle") }
            ModulesTab()
                .tabItem { Label("Modules", systemImage: "square.grid.2x2") }
            FilesTab()
                .tabItem { Label("Files", systemImage: "folder") }
        }
    }
}
