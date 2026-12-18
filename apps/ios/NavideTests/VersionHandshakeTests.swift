import XCTest
@testable import Navide

final class VersionHandshakeTests: XCTestCase {
    func testMissingOrLowerIsTooOldHigherIsFine() {
        XCTAssertTrue(desktopTooOld(nil))
        XCTAssertTrue(desktopTooOld(0))
        XCTAssertFalse(desktopTooOld(1))
        XCTAssertFalse(desktopTooOld(7))
    }

    func testOnlyWholeNumbersCount() {
        XCTAssertEqual(mobileProtocolValue(2), 2)
        XCTAssertNil(mobileProtocolValue(nil))
        XCTAssertNil(mobileProtocolValue("1"))
        XCTAssertNil(mobileProtocolValue(true))
        XCTAssertNil(mobileProtocolValue(1.5))
    }

    func testRosterCarriesEachComputersVersion() throws {
        let frame = try XCTUnwrap(parseFrame(#"{"type":"mobile.roster","desktops":[{"deviceId":"a","deviceName":"New","navideVersion":"0.2.59","mobileProtocol":1,"panes":[]},{"deviceId":"b","deviceName":"Old","panes":[]}]}"#))
        let roster = parseRoster(frame["desktops"])
        XCTAssertEqual(roster.map(\.navideVersion), ["0.2.59", nil])
        XCTAssertEqual(roster.map(\.mobileProtocol), [1, nil])
        XCTAssertEqual(roster.map(\.needsUpdate), [false, true])
    }

    func testHelloSaysWhatThePhoneIs() throws {
        let hello = try XCTUnwrap(parseFrame(helloFrame(phoneId: "p", token: "t", locale: nil)))
        XCTAssertEqual(hello["mobileProtocol"] as? Int, phoneMobileProtocol)
        XCTAssertEqual(str(hello["appVersion"]), Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String)
        XCTAssertNotNil(str(hello["appVersion"]))
    }

    func testApprovalFromAnOlderComputer() {
        XCTAssertTrue(approvalFromTooOldDesktop(["type": "mobile.pair.approved"]))
        XCTAssertFalse(approvalFromTooOldDesktop(["type": "mobile.pair.approved", "navideVersion": "0.2.59", "mobileProtocol": 1]))
    }

    func testTheDemoComputerIsNotTooOld() {
        XCTAssertFalse(desktopTooOld(phoneMobileProtocol))
    }
}
