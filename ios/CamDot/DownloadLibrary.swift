import SwiftUI
import UIKit
import CamDotKit

struct DownloadJob: Identifiable, Codable, Equatable {
    var id: UUID
    var sourceURL: String
    var moduleID: String
    var moduleName: String
    var fileName: String
    var status: String
    var progress: Double
    var message: String
    var bytes: Int64
}

@MainActor
final class DownloadLibrary: ObservableObject {
    @Published private(set) var catalog: [DownloadModule] = []
    @Published private(set) var installed: Set<String> = []
    @Published private(set) var jobs: [DownloadJob] = []
    @Published var lastError = ""
    @Published private(set) var loadError = ""

    private let store: InstalledModuleStore
    private let transfer: LocalTransfer
    private let mediaRoot: URL
    private let jobsURL: URL
    private var tasks: [UUID: Task<Void, Never>] = [:]

    init() {
        let fileManager = FileManager.default
        let support = fileManager.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("CamDot", isDirectory: true)
        let documents = fileManager.urls(for: .documentDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("CamDot", isDirectory: true)
        try? fileManager.createDirectory(at: support, withIntermediateDirectories: true)
        try? fileManager.createDirectory(at: documents, withIntermediateDirectories: true)
        store = InstalledModuleStore(root: support)
        mediaRoot = documents
        jobsURL = support.appendingPathComponent("jobs.json")
        transfer = LocalTransfer()
        do {
            catalog = try ModuleCatalog.loadBundled().modules
        } catch {
            loadError = error.localizedDescription
        }
        installed = store.installedIDs()
        jobs = Self.readJobs(from: jobsURL).map { job in
            var copy = job
            if copy.status == "downloading" || copy.status == "queued" {
                copy.status = "failed"
                copy.message = "Stopped when the app closed. Start the download again."
            }
            return copy
        }
        writeJobs()
    }

    func isInstalled(_ id: String) -> Bool {
        installed.contains(id)
    }

    func install(_ module: DownloadModule) throws {
        if module.engine == "unavailable" { throw TransferError.unavailable }
        _ = try store.install(module)
        installed = store.installedIDs()
    }

    func uninstall(_ id: String) {
        try? store.uninstall(id)
        installed = store.installedIDs()
    }

    func start(_ text: String) {
        lastError = ""
        guard let url = LinkResolver.normalize(text) else {
            lastError = "Enter an http or https link."
            return
        }
        guard let module = LinkResolver.module(for: url, in: catalog) else {
            lastError = "No included module matches this link."
            return
        }
        if module.engine == "unavailable" {
            lastError = TransferError.unavailable.localizedDescription
            return
        }
        if !isInstalled(module.id) {
            do {
                try install(module)
            } catch {
                lastError = error.localizedDescription
                return
            }
        }
        let job = DownloadJob(
            id: UUID(),
            sourceURL: url.absoluteString,
            moduleID: module.id,
            moduleName: module.name,
            fileName: "",
            status: "downloading",
            progress: 0,
            message: "Saving on this iPhone",
            bytes: 0
        )
        jobs.insert(job, at: 0)
        writeJobs()
        let id = job.id
        tasks[id] = Task { [weak self] in
            await self?.run(id: id, url: url, module: module)
        }
    }

    func cancel(_ id: UUID) {
        tasks[id]?.cancel()
    }

    func remove(_ id: UUID) {
        tasks[id]?.cancel()
        tasks[id] = nil
        if let job = jobs.first(where: { $0.id == id }), !job.fileName.isEmpty {
            try? FileManager.default.removeItem(at: fileURL(for: job))
        }
        jobs.removeAll { $0.id == id }
        writeJobs()
    }

    func fileURL(for job: DownloadJob) -> URL {
        mediaRoot.appendingPathComponent(job.moduleID).appendingPathComponent(job.fileName)
    }

    private func run(id: UUID, url: URL, module: DownloadModule) async {
        let background = UIApplication.shared.beginBackgroundTask(withName: "CamDotSave") {}
        defer { UIApplication.shared.endBackgroundTask(background) }
        let folder = mediaRoot.appendingPathComponent(module.id, isDirectory: true)
        do {
            let saved = try await transfer.download(pageURL: url, module: module, into: folder) { [weak self] progress in
                Task { @MainActor in
                    self?.update(id) { $0.progress = progress }
                }
            }
            let size = (try? FileManager.default.attributesOfItem(atPath: saved.path)[.size] as? NSNumber)?.int64Value ?? 0
            update(id) {
                $0.status = "done"
                $0.progress = 1
                $0.fileName = saved.lastPathComponent
                $0.bytes = size
                $0.message = "Saved in Files"
            }
        } catch is CancellationError {
            update(id) {
                $0.status = "cancelled"
                $0.message = "Cancelled"
            }
        } catch {
            update(id) {
                $0.status = "failed"
                $0.message = error.localizedDescription
            }
        }
        tasks[id] = nil
        writeJobs()
    }

    private func update(_ id: UUID, _ body: (inout DownloadJob) -> Void) {
        guard let index = jobs.firstIndex(where: { $0.id == id }) else { return }
        body(&jobs[index])
    }

    private func writeJobs() {
        guard let data = try? JSONEncoder().encode(jobs) else { return }
        try? data.write(to: jobsURL, options: .atomic)
    }

    private static func readJobs(from url: URL) -> [DownloadJob] {
        guard let data = try? Data(contentsOf: url) else { return [] }
        return (try? JSONDecoder().decode([DownloadJob].self, from: data)) ?? []
    }
}
