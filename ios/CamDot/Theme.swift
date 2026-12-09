import SwiftUI

enum CamDotTheme {
    static let accent = Color(red: 0, green: 177 / 255, blue: 106 / 255)
}

enum ByteText {
    static func string(_ bytes: Int64) -> String {
        ByteCountFormatter.string(fromByteCount: bytes, countStyle: .file)
    }
}
