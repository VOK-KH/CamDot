// swift-tools-version: 5.9
import PackageDescription

let package = Package(
    name: "CamDotKit",
    platforms: [
        .iOS(.v17),
        .macOS(.v13),
    ],
    products: [
        .library(name: "CamDotKit", targets: ["CamDotKit"]),
    ],
    targets: [
        .target(
            name: "CamDotKit",
            resources: [
                .process("Resources/modules.json"),
            ]
        ),
        .testTarget(
            name: "CamDotKitTests",
            dependencies: ["CamDotKit"]
        ),
    ]
)
