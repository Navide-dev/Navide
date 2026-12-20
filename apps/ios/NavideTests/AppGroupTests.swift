import XCTest
@testable import Navide

/// The app and the widget share their data through one App Group, so both entitlements must name the one the code opens.
final class AppGroupTests: XCTestCase {
    private let config = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("Config")

    private func groups(_ file: String) throws -> [String] {
        let data = try Data(contentsOf: config.appendingPathComponent(file))
        let plist = try XCTUnwrap(PropertyListSerialization.propertyList(from: data, format: nil) as? [String: Any])
        return try XCTUnwrap(plist["com.apple.security.application-groups"] as? [String])
    }

    func testTheAppAndTheWidgetShareTheGroupTheCodeOpens() throws {
        XCTAssertEqual(WidgetSnapshot.appGroup, "group.dev.navide.mobile.nt")
        XCTAssertEqual(try groups("Navide.entitlements"), [WidgetSnapshot.appGroup])
        XCTAssertEqual(try groups("NavideWidget.entitlements"), [WidgetSnapshot.appGroup])
    }

    func testTheWidgetIdIsTheAppIdWithASuffix() throws {
        let project = try String(contentsOf: config.deletingLastPathComponent().appendingPathComponent("Navide.xcodeproj/project.pbxproj"), encoding: .utf8)
        // Every build configuration of a target, found by the entitlements file it signs with.
        func ids(_ entitlements: String) -> Set<String> {
            Set(project.components(separatedBy: "isa = XCBuildConfiguration;").dropFirst()
                .filter { $0.contains("CODE_SIGN_ENTITLEMENTS = Config/\(entitlements);") }
                .compactMap { block in
                    block.split(separator: "\n").first { $0.contains("PRODUCT_BUNDLE_IDENTIFIER =") }
                        .map { $0.split(separator: "=")[1].trimmingCharacters(in: CharacterSet(charactersIn: " ;")) }
                })
        }
        XCTAssertEqual(ids("Navide.entitlements"), ["dev.navide.mobile.nt"])
        XCTAssertEqual(ids("NavideWidget.entitlements"), Set(ids("Navide.entitlements").map { $0 + ".widget" }))
    }
}
