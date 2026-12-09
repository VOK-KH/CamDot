import Foundation

public struct DownloadModule: Codable, Identifiable, Hashable, Sendable {
    public var id: String
    public var name: String
    public var hosts: [String]
    public var status: String
    public var features: [String]
    public var limits: [String]
    public var group: String
    public var engine: String
    public var local: Bool
    public var price: String
    public var source: String

    public init(
        id: String,
        name: String,
        hosts: [String],
        status: String,
        features: [String],
        limits: [String],
        group: String,
        engine: String,
        local: Bool,
        price: String,
        source: String
    ) {
        self.id = id
        self.name = name
        self.hosts = hosts
        self.status = status
        self.features = features
        self.limits = limits
        self.group = group
        self.engine = engine
        self.local = local
        self.price = price
        self.source = source
    }
}

public struct ModuleCatalogFile: Codable, Sendable {
    public var source: String
    public var price: String
    public var modules: [DownloadModule]
}

public enum CatalogError: Error, LocalizedError, Equatable {
    case missing
    case invalid
    case serverNotAllowed
    case notLocal
    case notFree

    public var errorDescription: String? {
        switch self {
        case .missing:
            return "The module list is missing from the app."
        case .invalid:
            return "The module list could not be read."
        case .serverNotAllowed:
            return "Module list must be the copy stored in the app."
        case .notLocal:
            return "A module in this build is not stored on the device."
        case .notFree:
            return "A module in this build is not free."
        }
    }
}

public enum ModuleCatalog {
    private static let blockedKeys = ["server", "endpoint", "downloadURL", "packageURL"]

    public static func loadBundled() throws -> ModuleCatalogFile {
        guard let url = Bundle.module.url(forResource: "modules", withExtension: "json") else {
            throw CatalogError.missing
        }
        return try load(data: Data(contentsOf: url))
    }

    public static func load(data: Data) throws -> ModuleCatalogFile {
        let object = try JSONSerialization.jsonObject(with: data)
        guard let root = object as? [String: Any] else { throw CatalogError.invalid }
        try rejectRemoteKeys(root)
        if let modules = root["modules"] as? [[String: Any]] {
            for module in modules {
                try rejectRemoteKeys(module)
            }
        }
        let file = try JSONDecoder().decode(ModuleCatalogFile.self, from: data)
        guard file.source == "bundle" else { throw CatalogError.notLocal }
        guard file.price == "free" else { throw CatalogError.notFree }
        for module in file.modules {
            guard module.local, module.source == "bundle" else { throw CatalogError.notLocal }
            guard module.price == "free" else { throw CatalogError.notFree }
        }
        return file
    }

    private static func rejectRemoteKeys(_ object: [String: Any]) throws {
        for key in blockedKeys where object[key] != nil {
            throw CatalogError.serverNotAllowed
        }
    }
}

public struct InstalledModuleStore: Sendable {
    public var root: URL

    public init(root: URL) {
        self.root = root
    }

    public func install(_ module: DownloadModule) throws -> URL {
        let url = try fileURL(module.id)
        try FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        try encoder.encode(module).write(to: url, options: .atomic)
        return url
    }

    public func uninstall(_ id: String) throws {
        let url = try fileURL(id)
        if FileManager.default.fileExists(atPath: url.path) {
            try FileManager.default.removeItem(at: url)
        }
    }

    public func isInstalled(_ id: String) -> Bool {
        guard let url = try? fileURL(id) else { return false }
        return FileManager.default.fileExists(atPath: url.path)
    }

    public func installedIDs() -> Set<String> {
        let dir = root.appendingPathComponent("modules", isDirectory: true)
        let files = (try? FileManager.default.contentsOfDirectory(
            at: dir,
            includingPropertiesForKeys: nil
        )) ?? []
        return Set(files.filter { $0.pathExtension == "json" }.map { $0.deletingPathExtension().lastPathComponent })
    }

    private func fileURL(_ id: String) throws -> URL {
        guard id.range(of: "^[A-Za-z0-9_-]+$", options: .regularExpression) != nil else {
            throw CatalogError.invalid
        }
        return root
            .appendingPathComponent("modules", isDirectory: true)
            .appendingPathComponent("\(id).json")
    }
}
