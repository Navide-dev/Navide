package dev.navide.mobile

import dev.navide.mobile.connection.PairErrorCode
import dev.navide.mobile.connection.pairErrorCode
import dev.navide.mobile.connection.pairRejectedCode
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.acceptApproval
import dev.navide.mobile.pairing.approvalMessage
import dev.navide.mobile.pairing.approvalMessageV2
import dev.navide.mobile.pairing.codeHash
import dev.navide.mobile.pairing.codeProof
import dev.navide.mobile.pairing.pairingCode
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Expected values were produced by the TypeScript client (apps/mobile, the removed Expo app; see git history) from the
 * same inputs, so both implementations agree byte for byte. The keys come from
 * obviously fake fixed seeds (1..32 and 0xa0..0xbf), never real keys.
 */
class PairingCryptoTest {
    private val desk = PhoneKeys(ByteArray(32) { (it + 1).toByte() })
    private val phone = PhoneKeys(ByteArray(32) { (0xa0 + it).toByte() })

    @Test
    fun publicKeysMatchTypeScript() {
        assertEquals("ebVWLo_mVPlAeLES6KmLp5AfhTrmlb7X4OORC60ElmQ", desk.publicKey)
        assertEquals("T9CZzNR9eJPf6ewkQU7LDZtUICMqrTDZHEZb4zy-ZcQ", phone.publicKey)
    }

    @Test
    fun pairingCodeMatchesDesktopVector() {
        assertEquals(
            "888618",
            pairingCode("AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8", "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8", "desktop-nonce", "phone-nonce"),
        )
        assertEquals("019212", pairingCode(desk.publicKey, phone.publicKey, "desk-nonce", "phone-nonce-1"))
        assertEquals("534850", pairingCode("A".repeat(43), phone.publicKey, "mock-nonce", "xyz"))
    }

    @Test
    fun codeProofMatchesDesktopVector() {
        assertEquals(
            "jGKtwg-i10QOa8Gjvuz2b5wPYccyYdz44ECVwOsuRTM",
            codeProof("one-time-code", "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8", "phone-nonce"),
        )
        assertEquals("YtLB7PfLV-X2ldDFIaZ_h_EGHItyvOFcXuhH8FHGSnM", codeProof("ABCD-1234", phone.publicKey, "phone-nonce-1"))
    }

    @Test
    fun codeHashIsHexSha256() {
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", codeHash("abc"))
        assertEquals("01ce39a48e5f5e14ef4a9074f5dfce4eea6d27d766ce554f6a9f92cf078e936b", codeHash("ABCD-1234"))
    }

    @Test
    fun approvalV1SignatureFromTypeScriptVerifies() {
        val tsSig = "W_DLE4RR-0T07ChzgGa-5A-1g_wYJh8_i-ylAXQC0j9UZsRzToE-k9z_CKYJReXEQ3XC2wlGazlHCCfVxRlOAA"
        val msg = approvalMessage("desk-1", phone.publicKey, "phone-nonce-1")
        assertEquals(tsSig, desk.sign(msg))
        assertTrue(verify(desk.publicKey, msg, tsSig))
        assertFalse(verify(desk.publicKey, approvalMessage("desk-2", phone.publicKey, "phone-nonce-1"), tsSig))
        assertFalse(verify(phone.publicKey, msg, tsSig))
        assertFalse(verify(desk.publicKey, msg, "not-a-signature"))
    }

    @Test
    fun approvalV2SignatureFromTypeScriptVerifies() {
        val tsSig = "gDn66XOYKs8hUBZGZmlgzjGz49x2GcEMMhG_jbxByoxPKQ6nL0ix0aaE4hP_jK8fbvXSy2fDZR-uiA8mO__YDw"
        val msg = approvalMessageV2("desk-1", "phone-9", phone.publicKey, "phone-nonce-1", 1_900_000_000_000)
        assertEquals(tsSig, desk.sign(msg))
        assertTrue(verify(desk.publicKey, msg, tsSig))
    }

    private val offer = PairOffer("desk-1", desk.publicKey, "desk-nonce", "ABCD-1234")

    private fun approved(sig: String, version: Int?, phoneId: String = "phone-9", expiresAt: Long? = null) = buildJsonObject {
        put("type", "mobile.pair.approved")
        put("phoneId", phoneId)
        put("token", "fake-token")
        put("deviceName", "Desk")
        put("signature", sig)
        if (version != null) put("signatureVersion", version)
        if (expiresAt != null) put("expiresAt", JsonPrimitive(expiresAt))
    }

    @Test
    fun acceptsV1Approval() {
        val sig = desk.sign(approvalMessage("desk-1", phone.publicKey, "phone-nonce-1"))
        val c = acceptApproval(offer, phone.publicKey, "phone-nonce-1", approved(sig, null), now = 0)
        assertNotNull(c)
        assertEquals("phone-9", c!!.phoneId)
        assertEquals("Desk", c.desktops.single().deviceName)
        assertEquals(desk.publicKey, c.desktops.single().signingKey)
        // A signature for another nonce is refused.
        assertNull(acceptApproval(offer, phone.publicKey, "other-nonce", approved(sig, null), now = 0))
    }

    @Test
    fun acceptsV2ApprovalOnlyBeforeExpiryAndForTheSignedPhoneId() {
        val exp = 1_900_000_000_000
        val sig = desk.sign(approvalMessageV2("desk-1", "phone-9", phone.publicKey, "phone-nonce-1", exp))
        assertNotNull(acceptApproval(offer, phone.publicKey, "phone-nonce-1", approved(sig, 2, expiresAt = exp), now = exp - 1))
        assertNull(acceptApproval(offer, phone.publicKey, "phone-nonce-1", approved(sig, 2, expiresAt = exp), now = exp))
        assertNull(acceptApproval(offer, phone.publicKey, "phone-nonce-1", approved(sig, 2, phoneId = "phone-x", expiresAt = exp), now = 0))
        assertNull(acceptApproval(offer, phone.publicKey, "phone-nonce-1", approved(sig, 2), now = 0))
        // A v2 signature presented as v1 does not verify.
        assertNull(acceptApproval(offer, phone.publicKey, "phone-nonce-1", approved(sig, null, expiresAt = exp), now = 0))
        assertNull(acceptApproval(offer, phone.publicKey, "phone-nonce-1", approved(sig, 3, expiresAt = exp), now = 0))
    }

    @Test
    fun serverErrorCodesMapToPairingErrors() {
        assertEquals(PairErrorCode.RateLimited, pairErrorCode("rate_limited", false))
        assertEquals(PairErrorCode.InvalidCode, pairErrorCode("invalid_code", false))
        assertEquals(PairErrorCode.DesktopOffline, pairErrorCode("desktop_offline", false))
        assertEquals(PairErrorCode.Network, pairErrorCode("something_new", false))
        assertEquals(PairErrorCode.Expired, pairErrorCode("expired", false))
        assertEquals(PairErrorCode.TimedOut, pairErrorCode("expired", true))
    }

    @Test
    fun aWrongCodeAsksForANewOneInsteadOfSayingDeclined() {
        assertEquals(PairErrorCode.InvalidCode, pairRejectedCode("bad_proof"))
        assertEquals(PairErrorCode.Rejected, pairRejectedCode("declined"))
        assertEquals(PairErrorCode.Rejected, pairRejectedCode(null))
        assertEquals(PairErrorCode.Rejected, pairRejectedCode("something_new"))
    }
}
