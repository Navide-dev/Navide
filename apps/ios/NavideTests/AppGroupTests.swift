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
}
