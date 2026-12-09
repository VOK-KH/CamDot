import XCTest
@testable import CamDotKit

final class CamDotKitTests: XCTestCase {
    func testBundledCatalogIsLocalAndFree() throws {
        let file = try ModuleCatalog.loadBundled()
        XCTAssertEqual(file.source, "bundle")
        XCTAssertEqual(file.price, "free")
        XCTAssertGreaterThan(file.modules.count, 20)
        XCTAssertTrue(file.modules.allSatisfy { $0.local && $0.price == "free" && $0.source == "bundle" })
        XCTAssertEqual(file.modules.first { $0.id == "youtube" }?.group, "Social")
        XCTAssertEqual(file.modules.first { $0.id == "hongguo" }?.engine, "page")
        XCTAssertEqual(file.modules.first { $0.id == "scraped" }?.engine, "direct")
        XCTAssertEqual(file.modules.first { $0.id == "generic" }?.engine, "unavailable")
    }

    func testCatalogRejectsAServerPointer() {
        let json = """
        {"source":"bundle","price":"free","server":"https://example.com","modules":[]}
        """
        XCTAssertThrowsError(try ModuleCatalog.load(data: Data(json.utf8))) { error in
            XCTAssertEqual(error as? CatalogError, CatalogError.serverNotAllowed)
        }
    }

    func testInstallWritesALocalModuleFile() throws {
        let file = try ModuleCatalog.loadBundled()
        let module = try XCTUnwrap(file.modules.first { $0.id == "youtube" })
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let store = InstalledModuleStore(root: root)
        let url = try store.install(module)
        XCTAssertTrue(url.path.contains("/modules/youtube.json"))
        let saved = try JSONDecoder().decode(DownloadModule.self, from: Data(contentsOf: url))
        XCTAssertTrue(saved.local)
        XCTAssertEqual(saved.price, "free")
        XCTAssertEqual(saved.source, "bundle")
        XCTAssertTrue(store.installedIDs().contains("youtube"))
        try store.uninstall("youtube")
        XCTAssertFalse(store.isInstalled("youtube"))
    }

    func testHostAndDirectLinkMatching() throws {
        let modules = try ModuleCatalog.loadBundled().modules
        let youtube = try XCTUnwrap(LinkResolver.normalize("  www.youtube.com/watch?v=abc "))
        XCTAssertEqual(LinkResolver.module(for: youtube, in: modules)?.id, "youtube")
        let short = try XCTUnwrap(LinkResolver.normalize("https://youtu.be/abc"))
        XCTAssertEqual(LinkResolver.module(for: short, in: modules)?.id, "youtube")
        let file = try XCTUnwrap(LinkResolver.normalize("https://cdn.example.com/a/clip.mp4"))
        XCTAssertEqual(LinkResolver.module(for: file, in: modules)?.id, "scraped")
        XCTAssertNil(LinkResolver.normalize("ftp://example.com/a.mp4"))
    }

    func testPageMediaPrefersVideo() {
        let html = """
        <html><head>
        <meta property="og:image" content="https://cdn.example.com/cover.jpg">
        <meta property="og:video" content="https://cdn.example.com/watch?file=a.mp4&amp;x=1">
        </head><body><video src="/relative/clip.mp4"></video></body></html>
        """
        let page = URL(string: "https://videos.example.com/post/1")!
        let found = LinkResolver.mediaURLs(inHTML: html, pageURL: page)
        XCTAssertEqual(found.first?.absoluteString, "https://cdn.example.com/watch?file=a.mp4&x=1")
        XCTAssertTrue(found.contains(URL(string: "https://videos.example.com/relative/clip.mp4")!))
    }

    func testMasterPlaylistPicksHighestBandwidth() {
        let master = """
        #EXTM3U
        #EXT-X-STREAM-INF:BANDWIDTH=800000
        low/index.m3u8

        #EXT-X-STREAM-INF:BANDWIDTH=4500000
        hi/index.m3u8
        """
        let playlist = URL(string: "https://cdn.example.com/v/master.m3u8")!
        let best = LinkResolver.bestVariant(inPlaylist: master, playlistURL: playlist)
        XCTAssertEqual(best?.absoluteString, "https://cdn.example.com/v/hi/index.m3u8")
        let media = """
        #EXTM3U
        #EXT-X-MAP:URI="init.mp4"
        #EXTINF:4,
        seg-1.m4s
        #EXTINF:4,
        seg-2.m4s
        """
        let mediaURL = URL(string: "https://cdn.example.com/v/hi/index.m3u8")!
        let segments = LinkResolver.segmentURLs(inPlaylist: media, playlistURL: mediaURL)
        XCTAssertEqual(segments.map(\.lastPathComponent), ["init.mp4", "seg-1.m4s", "seg-2.m4s"])
    }

    func testPageDownloadSavesTheVideoLocally() async throws {
        let page = "https://www.youtube.com/watch?v=abc"
        let media = "https://cdn.example.com/v.mp4"
        FixtureProtocol.set([
            page: Fixture(status: 200, type: "text/html", body: Data(
                "<meta property=\"og:video\" content=\"\(media)\">".utf8
            )),
            media: Fixture(status: 200, type: "video/mp4", body: Data("fake-video".utf8)),
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FixtureProtocol.self]
        let transfer = LocalTransfer(configuration: config, timeout: 8)
        let module = try XCTUnwrap(try ModuleCatalog.loadBundled().modules.first { $0.id == "youtube" })
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let saved = try await transfer.download(
            pageURL: URL(string: page)!,
            module: module,
            into: folder,
            onProgress: { _ in }
        )
        let body = try Data(contentsOf: saved)
        XCTAssertEqual(String(decoding: body, as: UTF8.self), "fake-video")
        XCTAssertEqual(saved.lastPathComponent, "v.mp4")
        XCTAssertTrue(saved.path.hasPrefix(folder.path))
    }

    func testHLSSegmentsAreJoined() async throws {
        let master = "https://cdn.example.com/master.m3u8"
        let media = "https://cdn.example.com/hi.m3u8"
        let seg = "https://cdn.example.com/a.ts"
        FixtureProtocol.set([
            master: Fixture(status: 200, type: "application/vnd.apple.mpegurl", body: Data(
                "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=2000\nhi.m3u8\n".utf8
            )),
            media: Fixture(status: 200, type: "application/vnd.apple.mpegurl", body: Data(
                "#EXTM3U\n#EXTINF:2,\na.ts\n".utf8
            )),
            seg: Fixture(status: 200, type: "video/mp2t", body: Data("seg-bytes".utf8)),
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FixtureProtocol.self]
        let transfer = LocalTransfer(configuration: config, timeout: 8)
        let module = try ModuleCatalog.loadBundled().modules.first { $0.id == "scraped" }!
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let saved = try await transfer.download(
            pageURL: URL(string: master)!,
            module: module,
            into: folder,
            onProgress: { _ in }
        )
        XCTAssertEqual(try String(contentsOf: saved, encoding: .utf8), "seg-bytes")
        XCTAssertEqual(saved.pathExtension, "ts")
    }
}

private struct Fixture {
    var status: Int
    var type: String
    var body: Data
}

private final class FixtureProtocol: URLProtocol {
    private static let lock = NSLock()
    private static var routes: [String: Fixture] = [:]

    static func set(_ routes: [String: Fixture]) {
        lock.lock()
        for (key, value) in routes {
            self.routes[key] = value
        }
        lock.unlock()
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        let url = request.url?.absoluteString ?? ""
        Self.lock.lock()
        let fixture = Self.routes[url] ?? Fixture(status: 404, type: "text/plain", body: Data("missing \(url)".utf8))
        Self.lock.unlock()
        let response = HTTPURLResponse(
            url: request.url!,
            statusCode: fixture.status,
            httpVersion: "HTTP/1.1",
            headerFields: [
                "Content-Type": fixture.type,
                "Content-Length": "\(fixture.body.count)",
            ]
        )!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: fixture.body)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
