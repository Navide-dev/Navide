import XCTest

/// A Release build with no server address would run on the demo computer, so the build refuses it.
final class ReleaseConfigTests: XCTestCase {
    private let project = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("Navide.xcodeproj/project.pbxproj")

    func testAppBuildChecksTheServerAddressFirst() throws {
        let text = try String(contentsOf: project, encoding: .utf8)
        // The app target's phases start with the check, before anything is compiled.
        XCTAssertTrue(text.contains("buildPhases = (\n\t\t\t\tAA0000000000000000000205 /* Check server address */,\n\t\t\t\tAA0000000000000000000201 /* Sources */,"))
        let phase = try XCTUnwrap(text.range(of: "AA0000000000000000000205 /* Check server address */ = {").map { String(text[$0.lowerBound...].prefix(900)) })
        XCTAssertTrue(phase.contains("isa = PBXShellScriptBuildPhase;"))
        XCTAssertTrue(phase.contains("\\\"$CONFIGURATION\\\" = \\\"Release\\\""))
        XCTAssertTrue(phase.contains("wss://?*) ;;"))
        XCTAssertTrue(phase.contains("exit 1"))
    }

    func testReleaseHasTheServerAndDebugTheDemo() throws {
        let text = try String(contentsOf: project, encoding: .utf8)
        func url(_ config: String) -> String? {
            // The app target's configuration: the one with the app's bundle id.
            let blocks = text.components(separatedBy: "isa = XCBuildConfiguration;").dropFirst()
            let block = blocks.first { $0.contains("PRODUCT_BUNDLE_IDENTIFIER = dev.navide.mobile.nt;") && $0.contains("name = \(config);") }
            guard let line = block?.split(separator: "\n").first(where: { $0.contains("NAVIDE_SERVER_URL =") }) else { return nil }
            return line.split(separator: "\"", omittingEmptySubsequences: false).dropFirst().first.map(String.init)
        }
        XCTAssertEqual(url("Release"), "wss://server.navide.dev/ws")
        XCTAssertEqual(url("Debug"), "")
    }
}
