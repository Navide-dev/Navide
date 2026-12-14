import XCTest
@testable import Navide

final class ShareSealTests: XCTestCase {
    private let seed = sha256(utf8("share-seal-tests-" + String(3)))
    private var signingKey: String { toBase64Url(Ed25519.publicKey(seed: seed)) }

    func testALinkSealedAndSignedForThisRequestOpensOnlyHere() throws {
        let key = ShareReplyKey()
        let url = "https://share.navide.dev/s/abc" + String(123) + "#k=x"
        let sealed = try XCTUnwrap(sealShareLink(url, replyKey: key.publicKey, reqId: "r1", phoneId: "p1", deviceId: "d1", signingSeed: seed))
        XCTAssertEqual(key.open(sealed, reqId: "r1", phoneId: "p1", deviceId: "d1", signingKey: signingKey), url)
        // Another request, phone or computer, or another key: nothing.
        XCTAssertNil(key.open(sealed, reqId: "r2", phoneId: "p1", deviceId: "d1", signingKey: signingKey))
        XCTAssertNil(key.open(sealed, reqId: "r1", phoneId: "p2", deviceId: "d1", signingKey: signingKey))
        XCTAssertNil(key.open(sealed, reqId: "r1", phoneId: "p1", deviceId: "d2", signingKey: signingKey))
        XCTAssertNil(ShareReplyKey().open(sealed, reqId: "r1", phoneId: "p1", deviceId: "d1", signingKey: signingKey))
        // A changed byte in ct fails.
        var ct = try XCTUnwrap(fromBase64Url(sealed.ct))
        ct[0] ^= 1
        XCTAssertNil(key.open(SealedLink(epk: sealed.epk, nonce: sealed.nonce, ct: toBase64Url(ct), sig: sealed.sig), reqId: "r1", phoneId: "p1", deviceId: "d1", signingKey: signingKey))
    }

    func testABoxTheComputerDidNotSignIsNotOpened() throws {
        let key = ShareReplyKey()
        // A relay seals its own link to the public reply key and signs with a key of its own.
        let forged = try XCTUnwrap(sealShareLink("https://share.navide.dev/s/evil", replyKey: key.publicKey, reqId: "r1", phoneId: "p1", deviceId: "d1",
                                                 signingSeed: sha256(utf8("relay"))))
        XCTAssertNil(key.open(forged, reqId: "r1", phoneId: "p1", deviceId: "d1", signingKey: signingKey))
        XCTAssertNil(key.open(SealedLink(epk: forged.epk, nonce: forged.nonce, ct: forged.ct), reqId: "r1", phoneId: "p1", deviceId: "d1", signingKey: signingKey))
    }

    func testOnlyShareLinksAreShown() throws {
        for good in ["https://share.navide.dev/s/abc#k=1", "https://share.navide.dev/s/x"] { XCTAssertTrue(isShareLink(good), good) }
        for bad in ["http://share.navide.dev/s/a", "https://share.navide.dev.evil.test/s/a", "https://evil.test/s/a",
                    "https://share.navide.dev/x/a", "https://share.navide.dev:8443/s/a", "https://u@share.navide.dev/s/a",
                    "javascript:alert(1)", "https://SHARE.navide.dev/s/a"] {
            XCTAssertFalse(isShareLink(bad), bad)
        }
        // Signed by the computer but not a share link: not shown.
        let key = ShareReplyKey()
        let other = try XCTUnwrap(sealShareLink("https://evil.test/s/a", replyKey: key.publicKey, reqId: "r", phoneId: "p", deviceId: "d", signingSeed: seed))
        XCTAssertNil(key.open(other, reqId: "r", phoneId: "p", deviceId: "d", signingKey: signingKey))
    }
}
