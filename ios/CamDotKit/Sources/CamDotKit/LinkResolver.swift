import Foundation

public enum LinkResolver {
    public static let videoExtensions: Set<String> = ["mp4", "m4v", "mov", "webm", "mkv", "ts"]
    public static let audioExtensions: Set<String> = ["mp3", "m4a", "aac", "wav", "ogg", "opus", "flac"]
    public static let imageExtensions: Set<String> = ["jpg", "jpeg", "png", "webp", "gif"]

    public static func normalize(_ text: String) -> URL? {
        var trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if !trimmed.contains("://") {
            trimmed = "https://" + trimmed
        }
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return nil
        }
        return url
    }

    public static func module(for url: URL, in modules: [DownloadModule]) -> DownloadModule? {
        let host = normalizedHost(url)
        let ext = url.pathExtension.lowercased()
        var best: (DownloadModule, Int)?
        var byExtension: DownloadModule?
        for module in modules where module.status == "active" && module.engine != "unavailable" {
            for pattern in module.hosts {
                let token = pattern.lowercased()
                if token.hasPrefix("*.") {
                    if ext == String(token.dropFirst(2)) {
                        byExtension = byExtension ?? module
                    }
                    continue
                }
                if token.contains(" ") || token.contains("(") { continue }
                if host == token || host.hasSuffix("." + token) {
                    if best == nil || token.count > best!.1 {
                        best = (module, token.count)
                    }
                }
            }
        }
        return best?.0 ?? byExtension
    }

    public static func isDirectFile(_ url: URL) -> Bool {
        let ext = url.pathExtension.lowercased()
        return videoExtensions.contains(ext) || audioExtensions.contains(ext) || imageExtensions.contains(ext)
    }

    public static func mediaURLs(inHTML html: String, pageURL: URL) -> [URL] {
        var ranked: [(Int, URL)] = []
        func add(_ raw: String, rank: Int) {
            guard let url = resolve(raw, against: pageURL), !isJunk(url) else { return }
            if ranked.contains(where: { $0.1 == url }) { return }
            ranked.append((rank, url))
        }

        for tag in matches("<meta\\b[^>]*>", in: html) {
            let key = (attr("property", in: tag) ?? attr("name", in: tag) ?? "").lowercased()
            let content = attr("content", in: tag) ?? ""
            if key.hasPrefix("og:video") || key == "twitter:player:stream" {
                add(content, rank: 0)
            } else if key == "og:image" || key == "twitter:image" {
                add(content, rank: 4)
            }
        }
        for tag in matches("<(?:video|source|audio)\\b[^>]*>", in: html) {
            if let src = attr("src", in: tag) {
                add(src, rank: 1)
            }
        }
        for raw in matches("https?://[^\\s\"'<>]+", in: html) {
            let cleaned = raw.trimmingCharacters(in: CharacterSet(charactersIn: "\\).,"))
            guard let url = URL(string: cleaned) else { continue }
            let ext = url.pathExtension.lowercased()
            if ext == "m3u8" || ext == "mpd" {
                add(cleaned, rank: 2)
            } else if videoExtensions.contains(ext) || audioExtensions.contains(ext) {
                add(cleaned, rank: 3)
            } else if imageExtensions.contains(ext) {
                add(cleaned, rank: 5)
            }
        }
        return ranked.sorted { $0.0 < $1.0 }.map(\.1)
    }

    public static func bestVariant(inPlaylist text: String, playlistURL: URL) -> URL? {
        let lines = text.components(separatedBy: .newlines)
        var pending: Int?
        var bestBandwidth = -1
        var bestURL: URL?
        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("#EXT-X-STREAM-INF") {
                pending = bandwidth(in: trimmed)
                continue
            }
            if trimmed.isEmpty || trimmed.hasPrefix("#") { continue }
            guard let bandwidth = pending,
                  let url = URL(string: trimmed, relativeTo: playlistURL)?.absoluteURL else {
                continue
            }
            pending = nil
            if bandwidth >= bestBandwidth {
                bestBandwidth = bandwidth
                bestURL = url
            }
        }
        return bestURL
    }

    public static func segmentURLs(inPlaylist text: String, playlistURL: URL) -> [URL] {
        text.components(separatedBy: .newlines).compactMap { line in
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("#EXT-X-MAP") {
                guard let uri = mapURI(trimmed) else { return nil }
                return URL(string: uri, relativeTo: playlistURL)?.absoluteURL
            }
            guard !trimmed.isEmpty, !trimmed.hasPrefix("#") else { return nil }
            return URL(string: trimmed, relativeTo: playlistURL)?.absoluteURL
        }
    }

    public static func fileName(for url: URL, moduleID: String, forceExtension: String? = nil) -> String {
        var base = url.lastPathComponent.removingPercentEncoding ?? url.lastPathComponent
        if base.isEmpty || base == "/" || base.contains("?") {
            base = ""
        }
        if base.isEmpty || !base.contains(".") {
            let ext = forceExtension ?? "bin"
            base = "\(moduleID)-\(UUID().uuidString.prefix(8)).\(ext)"
        } else if let forceExtension {
            let stem = (base as NSString).deletingPathExtension
            base = stem.isEmpty ? "\(moduleID).\(forceExtension)" : "\(stem).\(forceExtension)"
        }
        let illegal = CharacterSet(charactersIn: "/:\\?%*|\"<>")
        let cleaned = String(base.unicodeScalars.map { illegal.contains($0) ? "-" : Character($0) })
        let trimmed = cleaned.trimmingCharacters(in: CharacterSet(charactersIn: ". "))
        return trimmed.isEmpty ? "\(moduleID).bin" : trimmed
    }

    static func bandwidth(in line: String) -> Int {
        guard let range = line.range(of: "BANDWIDTH=") else { return 0 }
        let digits = line[range.upperBound...].prefix { $0.isNumber }
        return Int(digits) ?? 0
    }

    private static func mapURI(_ line: String) -> String? {
        guard let start = line.range(of: "URI=\"") else { return nil }
        let rest = line[start.upperBound...]
        guard let end = rest.firstIndex(of: "\"") else { return nil }
        return String(rest[..<end])
    }

    private static func normalizedHost(_ url: URL) -> String {
        var host = (url.host ?? "").lowercased()
        if host.hasPrefix("www.") {
            host = String(host.dropFirst(4))
        }
        return host
    }

    private static func resolve(_ raw: String, against page: URL) -> URL? {
        let decoded = raw
            .replacingOccurrences(of: "&amp;", with: "&")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !decoded.isEmpty,
              let url = URL(string: decoded, relativeTo: page)?.absoluteURL,
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return nil
        }
        return url
    }

    private static func isJunk(_ url: URL) -> Bool {
        let value = url.absoluteString.lowercased()
        if value.contains("favicon") || value.contains("pixel") || value.contains("1x1") || value.contains("spacer.gif") {
            return true
        }
        let ext = url.pathExtension.lowercased()
        return ["js", "css", "html", "htm", "php", "svg"].contains(ext)
    }

    private static func attr(_ name: String, in tag: String) -> String? {
        let pattern = "\\b\(name)\\s*=\\s*([\"'])(.*?)\\1"
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else {
            return nil
        }
        let range = NSRange(tag.startIndex..., in: tag)
        guard let match = regex.firstMatch(in: tag, range: range),
              let value = Range(match.range(at: 2), in: tag) else {
            return nil
        }
        return String(tag[value]).replacingOccurrences(of: "&amp;", with: "&")
    }

    private static func matches(_ pattern: String, in text: String) -> [String] {
        guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else {
            return []
        }
        let range = NSRange(text.startIndex..., in: text)
        return regex.matches(in: text, range: range).compactMap { match in
            guard let found = Range(match.range, in: text) else { return nil }
            return String(text[found])
        }
    }
}
