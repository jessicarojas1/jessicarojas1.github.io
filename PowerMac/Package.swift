// swift-tools-version: 5.9
// PowerMac — a PowerToys-style utility suite for macOS.
//
// Targets:
//   PowerMacCore      Foundation-only logic (color math, zone geometry, rename
//                     engine, calculator, hosts parser, text transforms, …).
//                     Portable: compiles on Linux for the CI image.
//   PowerMac          The macOS menu-bar app (AppKit + SwiftUI). macOS only.
//   PowerMacSelfTest  Dependency-free check runner for PowerMacCore. Used
//                     instead of XCTest so it runs with Command Line Tools
//                     alone and inside the Linux Docker image.
import PackageDescription

var targets: [Target] = [
    .target(name: "PowerMacCore", path: "Sources/PowerMacCore"),
    .executableTarget(
        name: "PowerMacSelfTest",
        dependencies: ["PowerMacCore"],
        path: "Sources/PowerMacSelfTest"
    ),
]

#if os(macOS)
// The app target needs AppKit/SwiftUI, so it only exists when building on macOS.
// On Linux (Docker CI) the package is just the core + self-test.
targets.append(
    .executableTarget(
        name: "PowerMac",
        dependencies: ["PowerMacCore"],
        path: "Sources/PowerMac"
    )
)
#endif

let package = Package(
    name: "PowerMac",
    platforms: [.macOS(.v14)],
    targets: targets
)
