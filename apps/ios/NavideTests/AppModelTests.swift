import XCTest
@testable import Navide

/// The demo computer end to end: pair, see panes, get prompts, send work and answer.
@MainActor
final class AppModelTests: XCTestCase {
    private var store: SecureStore!

    override func setUp() async throws {
        store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)")
    }

    override func tearDown() async throws {
        store.clearAll()
    }

    private func waitUntil(_ timeout: TimeInterval = 10, _ condition: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !condition() && Date() < end { try? await Task.sleep(nanoseconds: 50_000_000) }
    }

    func testDemoPairingRosterPromptsAndRevoke() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 0.2
        let model = AppModel(transport: mock, store: store)
        XCTAssertEqual(model.phase, .unpaired)

        let session = try await model.startPairing(mockOffer)
        XCTAssertEqual(session.code.count, 6)
        model.paired(try await session.approved())
        XCTAssertEqual(model.phase, .paired)
        XCTAssertNotNil(store.loadCredential())

        await waitUntil { model.connection == .online && !model.roster.isEmpty }
        XCTAssertEqual(model.roster.first?.deviceName, "Studio Mac")
        await waitUntil { model.prompts.contains { $0.paneName == "Release notes" } }
        let notes = try XCTUnwrap(model.prompts.first { $0.paneName == "Release notes" })
        XCTAssertTrue(notes.multiSelect)

        model.answer(notes, .options(["1", "2"], text: "and docs"))
        await waitUntil { model.answers[notes.promptId]?.state == .delivered }
        XCTAssertEqual(model.answers[notes.promptId]?.state, .delivered)
        await waitUntil { !model.prompts.contains { $0.promptId == notes.promptId } }

        let desk = try XCTUnwrap(model.roster.first)
        let pane = try XCTUnwrap(desk.panes.first { $0.name == "API tests" })
        model.send(deviceId: desk.deviceId, pane: pane, text: "run the tests", mode: .queue)
        await waitUntil { model.replies.contains { $0.paneName == "API tests" } }
        XCTAssertEqual(model.sent.first?.state, .delivered)
        XCTAssertEqual(model.replies.first?.inReplyTo, model.sent.first?.msgKey)

        mock.simulateRevoke()
        await waitUntil { model.phase == .unpaired }
        XCTAssertTrue(model.revoked)
        XCTAssertNil(store.loadCredential())
    }

    func testPairingErrorsFromTheDemoComputer() async {
        let model = AppModel(transport: MockTransport(), store: store)
        do {
            _ = try await model.startPairing(PairOffer(desktopId: "x", desktopKey: mockOffer.desktopKey, desktopNonce: "n", code: "rate-limited"))
            XCTFail("expected an error")
        } catch {
            XCTAssertEqual(error as? PairErrorCode, .rateLimited)
        }
    }
}
