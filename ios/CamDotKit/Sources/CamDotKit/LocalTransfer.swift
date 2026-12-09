import Foundation

public enum TransferError: Error, LocalizedError {
    case noMedia
    case unavailable
    case http(Int)
    case badResponse

    public var errorDescription: String? {
        switch self {
        case .noMedia:
            return "No public video, audio, or image was found for this link."
        case .unavailable:
            return "This module is not available on iPhone yet."
        case .http(let code):
            return "The link returned HTTP \(code)."
        case .badResponse:
            return "The link did not return a file."
        }
    }
}

public final class LocalTransfer: @unchecked Sendable {
    public var configuration: URLSessionConfiguration
    public var timeout: TimeInterval

    public init(configuration: URLSessionConfiguration = .ephemeral, timeout: TimeInterval = 180) {
        configuration.waitsForConnectivity = false
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.urlCache = nil
        self.configuration = configuration
        self.timeout = timeout
    }

    public func download(
        pageURL: URL,
        module: DownloadModule,
        into directory: URL,
        onProgress: @escaping (Double) -> Void
    ) async throws -> URL {
        if module.engine == "unavailable" { throw TransferError.unavailable }
        onProgress(0)
        let saved = try await fetch(
            url: pageURL,
            referer: nil,
            module: module,
            directory: directory,
            depth: 0,
            seen: [],
            onProgress: onProgress
        )
        onProgress(1)
        return saved
    }

    private func fetch(
        url: URL,
        referer: URL?,
        module: DownloadModule,
        directory: URL,
        depth: Int,
        seen: Set<String>,
        onProgress: @escaping (Double) -> Void
    ) async throws -> URL {
        if depth > 4 { throw TransferError.noMedia }
        var seen = seen
        if !seen.insert(url.absoluteString).inserted { throw TransferError.noMedia }

        let temp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let http = try await stream(url, referer: referer, to: temp, onProgress: onProgress)
        var keep = false
        defer {
            if !keep {
                try? FileManager.default.removeItem(at: temp)
            }
        }
        guard (200..<300).contains(http.statusCode) else { throw TransferError.http(http.statusCode) }

        let header = try readPrefix(temp, count: 512)
        let type = http.value(forHTTPHeaderField: "Content-Type") ?? ""
        switch sniff(contentType: type, url: url, header: header) {
        case .file:
            let dest = try uniqueDestination(
                directory: directory,
                name: LinkResolver.fileName(for: url, moduleID: module.id, forceExtension: nil)
            )
            try move(temp, to: dest)
            keep = true
            return dest
        case .playlist:
            let text = try readText(temp, limit: 2_000_000)
            return try await savePlaylist(
                text: text,
                playlistURL: url,
                referer: referer ?? url,
                module: module,
                directory: directory,
                depth: depth,
                seen: seen,
                onProgress: onProgress
            )
        case .html:
            if module.engine == "direct" || depth > 0 { throw TransferError.noMedia }
            let html = try readText(temp, limit: 1_500_000)
            guard let next = LinkResolver.mediaURLs(inHTML: html, pageURL: url).first else {
                throw TransferError.noMedia
            }
            return try await fetch(
                url: next,
                referer: url,
                module: module,
                directory: directory,
                depth: depth + 1,
                seen: seen,
                onProgress: onProgress
            )
        case .unknown:
            throw TransferError.noMedia
        }
    }

    private func savePlaylist(
        text: String,
        playlistURL: URL,
        referer: URL?,
        module: DownloadModule,
        directory: URL,
        depth: Int,
        seen: Set<String>,
        onProgress: @escaping (Double) -> Void
    ) async throws -> URL {
        if let variant = LinkResolver.bestVariant(inPlaylist: text, playlistURL: playlistURL) {
            return try await fetch(
                url: variant,
                referer: referer,
                module: module,
                directory: directory,
                depth: depth + 1,
                seen: seen,
                onProgress: onProgress
            )
        }
        let segments = LinkResolver.segmentURLs(inPlaylist: text, playlistURL: playlistURL)
        if segments.isEmpty { throw TransferError.noMedia }
        let fragmented = segments.contains {
            ["m4s", "mp4", "cmfv", "cmfa"].contains($0.pathExtension.lowercased())
        }
        let dest = try uniqueDestination(
            directory: directory,
            name: LinkResolver.fileName(
                for: playlistURL,
                moduleID: module.id,
                forceExtension: fragmented ? "mp4" : "ts"
            )
        )
        FileManager.default.createFile(atPath: dest.path, contents: nil)
        for (index, segment) in segments.enumerated() {
            try Task.checkCancellation()
            let part = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            let http = try await stream(segment, referer: referer ?? playlistURL, to: part, onProgress: { _ in })
            defer { try? FileManager.default.removeItem(at: part) }
            guard (200..<300).contains(http.statusCode) else { throw TransferError.http(http.statusCode) }
            try append(part, to: dest)
            onProgress(Double(index + 1) / Double(segments.count))
        }
        return dest
    }

    private func stream(
        _ url: URL,
        referer: URL?,
        to dest: URL,
        onProgress: @escaping (Double) -> Void
    ) async throws -> HTTPURLResponse {
        var request = URLRequest(url: url, timeoutInterval: timeout)
        request.setValue(Self.userAgent, forHTTPHeaderField: "User-Agent")
        if let referer {
            request.setValue(referer.absoluteString, forHTTPHeaderField: "Referer")
        }
        let box = StreamBox(destination: dest, onProgress: onProgress)
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                box.continuation = continuation
                let session = URLSession(configuration: configuration, delegate: box, delegateQueue: nil)
                box.session = session
                let task = session.dataTask(with: request)
                box.setTask(task)
                task.resume()
            }
        } onCancel: {
            box.cancel()
        }
    }

    private func uniqueDestination(directory: URL, name: String) throws -> URL {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let first = directory.appendingPathComponent(name)
        if !FileManager.default.fileExists(atPath: first.path) { return first }
        let stem = first.deletingPathExtension().lastPathComponent
        let ext = first.pathExtension
        for index in 2..<500 {
            let suffix = ext.isEmpty ? "-\(index)" : "-\(index).\(ext)"
            let next = directory.appendingPathComponent(stem + suffix)
            if !FileManager.default.fileExists(atPath: next.path) { return next }
        }
        throw TransferError.noMedia
    }

    private func move(_ source: URL, to dest: URL) throws {
        try FileManager.default.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        if FileManager.default.fileExists(atPath: dest.path) {
            try FileManager.default.removeItem(at: dest)
        }
        do {
            try FileManager.default.moveItem(at: source, to: dest)
        } catch {
            try FileManager.default.copyItem(at: source, to: dest)
            try? FileManager.default.removeItem(at: source)
        }
    }

    private func append(_ source: URL, to dest: URL) throws {
        if !FileManager.default.fileExists(atPath: dest.path) {
            FileManager.default.createFile(atPath: dest.path, contents: nil)
        }
        let output = try FileHandle(forWritingTo: dest)
        defer { try? output.close() }
        try output.seekToEnd()
        let input = try FileHandle(forReadingFrom: source)
        defer { try? input.close() }
        while true {
            let chunk = try input.read(upToCount: 256 * 1024)
            guard let chunk, !chunk.isEmpty else { break }
            try output.write(contentsOf: chunk)
        }
    }

    private func readPrefix(_ url: URL, count: Int) throws -> Data {
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        return try handle.read(upToCount: count) ?? Data()
    }

    private func readText(_ url: URL, limit: Int) throws -> String {
        let data = try readPrefix(url, count: limit)
        return String(data: data, encoding: .utf8) ?? String(decoding: data, as: UTF8.self)
    }

    private enum Payload {
        case file
        case html
        case playlist
        case unknown
    }

    private func sniff(contentType: String, url: URL, header: Data) -> Payload {
        let type = contentType.lowercased()
        if type.contains("mpegurl") || type.contains("m3u8") { return .playlist }
        if type.contains("text/html") || type.contains("xhtml") { return .html }
        if type.hasPrefix("video/") || type.hasPrefix("audio/") || type.hasPrefix("image/") { return .file }
        let ext = url.pathExtension.lowercased()
        if ext == "m3u8" { return .playlist }
        if LinkResolver.isDirectFile(url) { return .file }
        let prefix = (String(data: header.prefix(64), encoding: .utf8) ?? "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if prefix.hasPrefix("#EXTM3U") { return .playlist }
        if prefix.hasPrefix("<") { return .html }
        if type.contains("octet-stream") && !ext.isEmpty { return .file }
        return .unknown
    }

    private static let userAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
}

private final class StreamBox: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    let destination: URL
    let onProgress: (Double) -> Void
    let lock = NSLock()
    var session: URLSession?
    var task: URLSessionTask?
    var handle: FileHandle?
    var response: HTTPURLResponse?
    var expected: Int64 = -1
    var written: Int64 = 0
    var failure: Error?
    var continuation: CheckedContinuation<HTTPURLResponse, Error>?

    init(destination: URL, onProgress: @escaping (Double) -> Void) {
        self.destination = destination
        self.onProgress = onProgress
    }

    func setTask(_ task: URLSessionTask) {
        lock.lock()
        self.task = task
        lock.unlock()
    }

    func cancel() {
        lock.lock()
        let task = self.task
        lock.unlock()
        task?.cancel()
    }

    func urlSession(
        _ session: URLSession,
        dataTask: URLSessionDataTask,
        didReceive response: URLResponse,
        completionHandler: @escaping (URLSession.ResponseDisposition) -> Void
    ) {
        guard let http = response as? HTTPURLResponse else {
            failure = TransferError.badResponse
            completionHandler(.cancel)
            return
        }
        self.response = http
        expected = response.expectedContentLength
        do {
            if FileManager.default.fileExists(atPath: destination.path) {
                try FileManager.default.removeItem(at: destination)
            }
            FileManager.default.createFile(atPath: destination.path, contents: nil)
            handle = try FileHandle(forWritingTo: destination)
            completionHandler(.allow)
        } catch {
            failure = error
            completionHandler(.cancel)
        }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        do {
            try handle?.write(contentsOf: data)
            written += Int64(data.count)
            if expected > 0 {
                onProgress(min(0.99, Double(written) / Double(expected)))
            }
        } catch {
            failure = error
            dataTask.cancel()
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        try? handle?.close()
        handle = nil
        let result: Result<HTTPURLResponse, Error>
        let resolved = failure ?? error
        if let resolved {
            if failure == nil, let urlError = resolved as? URLError, urlError.code == .cancelled {
                result = .failure(CancellationError())
            } else {
                result = .failure(resolved)
            }
        } else if let response {
            result = .success(response)
        } else {
            result = .failure(TransferError.badResponse)
        }
        finish(result)
        session.finishTasksAndInvalidate()
    }

    private func finish(_ result: Result<HTTPURLResponse, Error>) {
        lock.lock()
        let continuation = self.continuation
        self.continuation = nil
        lock.unlock()
        continuation?.resume(with: result)
    }
}
