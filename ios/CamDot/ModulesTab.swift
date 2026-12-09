import SwiftUI
import CamDotKit

struct ModulesTab: View {
    @EnvironmentObject private var library: DownloadLibrary
    @State private var query = ""

    private var filtered: [DownloadModule] {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !text.isEmpty else { return library.catalog }
        return library.catalog.filter { module in
            module.name.lowercased().contains(text)
                || module.hosts.contains { $0.lowercased().contains(text) }
        }
    }

    var body: some View {
        NavigationStack {
            Group {
                if !library.loadError.isEmpty {
                    ContentUnavailableView(
                        "Modules missing",
                        systemImage: "shippingbox",
                        description: Text(library.loadError)
                    )
                } else {
                    List {
                        Section {
                            Text("Every download tool ships with CamDot and is free. Download copies it onto this iPhone.")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                            Text("\(library.installed.count) on this iPhone · \(library.catalog.filter { $0.engine != "unavailable" }.count) ready")
                                .font(.footnote)
                                .foregroundStyle(.secondary)
                        }
                        ForEach(Self.groupOrder, id: \.self) { group in
                            let rows = filtered.filter { $0.group == group }
                            if !rows.isEmpty {
                                Section(group) {
                                    ForEach(rows) { module in
                                        NavigationLink {
                                            ModuleDetailView(module: module)
                                        } label: {
                                            ModuleRow(module: module)
                                        }
                                        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
                                            if module.engine != "unavailable" && !library.isInstalled(module.id) {
                                                Button("Download") {
                                                    try? library.install(module)
                                                }
                                                .tint(CamDotTheme.accent)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    .searchable(text: $query, prompt: "Search hosts")
                }
            }
            .navigationTitle("Modules")
        }
    }

    private static let groupOrder = ["Social", "Drama", "Files", "Other"]
}

private struct ModuleRow: View {
    @EnvironmentObject private var library: DownloadLibrary
    let module: DownloadModule

    var body: some View {
        HStack(spacing: 12) {
            Text(String(module.name.prefix(1)))
                .font(.headline)
                .frame(width: 36, height: 36)
                .background(CamDotTheme.accent.opacity(0.16))
                .clipShape(Circle())
            VStack(alignment: .leading, spacing: 2) {
                Text(module.name)
                Text(module.hosts.prefix(2).joined(separator: ", "))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 8)
            status
        }
    }

    @ViewBuilder
    private var status: some View {
        if library.isInstalled(module.id) {
            Image(systemName: "checkmark.circle.fill")
                .foregroundStyle(.green)
                .accessibilityLabel("Downloaded")
        } else if module.engine == "unavailable" {
            Text("Soon")
                .font(.caption)
                .foregroundStyle(.secondary)
        } else {
            Text("Free")
                .font(.caption.weight(.semibold))
                .foregroundStyle(CamDotTheme.accent)
        }
    }
}

struct ModuleDetailView: View {
    @EnvironmentObject private var library: DownloadLibrary
    let module: DownloadModule

    var body: some View {
        List {
            Section {
                LabeledContent("Price", value: "Free")
                LabeledContent("Stored", value: library.isInstalled(module.id) ? "On this iPhone" : "In the app")
                Text(engineLine)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            Section("What it saves") {
                ForEach(module.features, id: \.self) { Text($0) }
            }
            if !module.limits.isEmpty {
                Section("Limits") {
                    ForEach(module.limits, id: \.self) { Text($0) }
                }
            }
            Section("Hosts") {
                Text(module.hosts.joined(separator: ", "))
            }
            Section {
                if library.isInstalled(module.id) {
                    Button("Remove from this iPhone", role: .destructive) {
                        library.uninstall(module.id)
                    }
                } else {
                    Button("Download") {
                        try? library.install(module)
                    }
                    .disabled(module.engine == "unavailable")
                }
            } footer: {
                Text("Download writes the module file from this app into storage on this iPhone. Saved videos stay in Files → CamDot.")
            }
        }
        .navigationTitle(module.name)
    }

    private var engineLine: String {
        switch module.engine {
        case "direct":
            return "Saves the file the link points at."
        case "page":
            return "Reads the public page on this iPhone and saves a video, audio, or image from it."
        default:
            return "Included in the list. This build does not download it yet."
        }
    }
}
