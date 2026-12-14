import XCTest
@testable import Navide

final class ShareSealTests: XCTestCase {
    func testALinkSealedToThisRequestOpensOnlyHere() throws {
        let key = ShareReplyKey()
        let url = "https://share.example.test/s/" + String(12345)
        let sealed = try XCTUnwrap(sealShareLink(url, replyKey: key.publicKey, reqId: "r1", phoneId: "p1", deviceId: "d1"))
        XCTAssertEqual(key.open(sealed, reqId: "r1", phoneId: "p1", deviceId: "d1"), url)
        // Another request, phone or computer (the aad and key differ), or another key: nothing.
        XCTAssertNil(key.open(sealed, reqId: "r2", phoneId: "p1", deviceId: "d1"))
        XCTAssertNil(key.open(sealed, reqId: "r1", phoneId: "p2", deviceId: "d1"))
        XCTAssertNil(key.open(sealed, reqId: "r1", phoneId: "p1", deviceId: "d2"))
        XCTAssertNil(ShareReplyKey().open(sealed, reqId: "r1", phoneId: "p1", deviceId: "d1"))
        // A changed byte in ct fails the tag.
        var ct = try XCTUnwrap(fromBase64Url(sealed.ct))
        ct[0] ^= 1
        XCTAssertNil(key.open(SealedLink(epk: sealed.epk, nonce: sealed.nonce, ct: toBase64Url(ct)), reqId: "r1", phoneId: "p1", deviceId: "d1"))
    }
}
