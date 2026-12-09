import SwiftUI
import UIKit
import CamDotKit

struct DownloadTab: View {
    @EnvironmentObject private var library: DownloadLibrary
    @State private var urlText = ""

    private var matched: DownloadModule? {
        guard let url = LinkResolver.normalize(urlText) else { return nil }
        return LinkResolver.module(for: url, in: library.catalog)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("https://…", text: $urlText, axis: .vertical)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .lineLimit(2...4)
                        .submitLabel(.go)
                        .onSubmit { library.start(urlText) }
                    Button("Paste") {
                        if let value = UIPasteboard.general.string {
                            urlText = value
                        }
                    }
                } header: {
                    Text("Link")
                } footer: {
                    Text("The file is saved on this iPhone, in the Files app under CamDot. Keep CamDot open until it finishes.")
                }

                if let module = matched {
                    Section("Module") {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(module.name)
                                .font(.headline)
                            Text(library.isInstalled(module.id) ? "Downloaded on this iPhone" : "Included in this app · free")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                            Text(engineLine(module))
                                .font(.subheadline)
                        }
                        .padding(.vertical, 4)
                    }
                }

                Section {
                    Button {
                        library.start(urlText)
                    } label: {
                        Text("Download file")
                            .frame(maxWidth: .infinity)
                    }
                    .disabled(LinkResolver.normalize(urlText) == nil)
                }

                if !library.lastError.isEmpty {
                    Section {
                        Text(library.lastError)
                            .foregroundStyle(.red)
                    }
                }
            }
            .navigationTitle("CamDot")
            .onChange(of: urlText) { _, _ in
                library.lastError = ""
            }
        }
    }

    private func engineLine(_ module: DownloadModule) -> String {
        switch module.engine {
        case "direct":
            return "Saves the file this link points at."
        case "page":
            return "Reads the public page on this iPhone and saves a video, audio, or image."
        default:
            return "This module is listed for a later build."
        }
    }
}
