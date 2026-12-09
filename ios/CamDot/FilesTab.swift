import SwiftUI

struct FilesTab: View {
    @EnvironmentObject private var library: DownloadLibrary

    var body: some View {
        NavigationStack {
            Group {
                if library.jobs.isEmpty {
                    ContentUnavailableView(
                        "No files yet",
                        systemImage: "arrow.down.doc",
                        description: Text("Downloads you start show up here and in the Files app under CamDot.")
                    )
                } else {
                    List {
                        ForEach(library.jobs) { job in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(job.fileName.isEmpty ? job.moduleName : job.fileName)
                                    .font(.headline)
                                    .lineLimit(1)
                                Text(job.moduleName)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                statusLine(job)
                                if job.status == "downloading" {
                                    if job.progress > 0 && job.progress < 1 {
                                        ProgressView(value: job.progress)
                                    } else {
                                        ProgressView()
                                    }
                                }
                            }
                            .padding(.vertical, 4)
                            .swipeActions {
                                if job.status == "downloading" {
                                    Button("Cancel") { library.cancel(job.id) }
                                        .tint(.orange)
                                }
                                Button("Delete", role: .destructive) {
                                    library.remove(job.id)
                                }
                            }
                        }
                    }
                }
            }
            .navigationTitle("Files")
        }
    }

    @ViewBuilder
    private func statusLine(_ job: DownloadJob) -> some View {
        HStack {
            Text(label(job))
                .font(.subheadline)
                .foregroundStyle(job.status == "failed" ? .red : .secondary)
            Spacer()
            if job.status == "done", job.bytes > 0 {
                Text(ByteText.string(job.bytes))
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if job.status == "done" {
                ShareLink(item: library.fileURL(for: job)) {
                    Image(systemName: "square.and.arrow.up")
                }
            }
        }
    }

    private func label(_ job: DownloadJob) -> String {
        switch job.status {
        case "downloading":
            return "Saving on this iPhone"
        case "done":
            return "Saved in Files"
        case "cancelled":
            return "Cancelled"
        default:
            return job.message
        }
    }
}
