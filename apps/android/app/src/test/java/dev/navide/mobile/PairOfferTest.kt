package dev.navide.mobile

import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.pairing.displayName
import dev.navide.mobile.pairing.parseOffer
import org.junit.Assert.assertEquals
import org.junit.Test
import java.net.URLEncoder

class PairOfferTest {
    private val key = toBase64Url(ByteArray(32) { it.toByte() })
    private fun link(name: String?) = "navide://pair?v=1&d=desk-1&k=$key&n=nonce&c=code" +
        (name?.let { "&name=" + URLEncoder.encode(it, "UTF-8").replace("+", "%20") } ?: "")

    @Test
    fun parsesTheName() {
        assertEquals("Studio Mac", requireNotNull(parseOffer(link("Studio Mac"))).name)
        assertEquals("Studio Mac", requireNotNull(parseOffer("navide://pair?v=1&d=desk-1&k=$key&n=nonce&c=code&name=Studio+Mac")).name)
    }

    @Test
    fun withoutANameShowsTheId() {
        val offer = requireNotNull(parseOffer(link(null)))
        assertEquals("desk-1", offer.name)
        assertEquals("desk-1", offer.desktopId)
    }

    @Test
    fun dropsBidiAndFormatCharacters() {
        assertEquals("Macexe.live", displayName("Mac‮exe.live‬", "id"))
        assertEquals("ab", displayName("⁦a‎b‏⁩​", "id"))
        assertEquals("Mac", requireNotNull(parseOffer(link("‮Mac"))).name)
    }

    @Test
    fun dropsNewlinesAndCollapsesWhitespace() {
        assertEquals("Studio Mac", displayName("Studio\nMac", "id"))
        assertEquals("a".repeat(63), displayName("a".repeat(63) + " b", "id"))
        assertEquals("Studio Mac", displayName("  Studio  　  Mac  ", "id"))
        assertEquals("Studio Mac", requireNotNull(parseOffer(link("Studio\r\n Mac\t"))).name)
    }

    @Test
    fun cutsTo64CodePoints() {
        assertEquals("x".repeat(64), displayName("x".repeat(100), "id"))
        val emoji = "😀"
        val cut = displayName(emoji.repeat(100), "id")
        assertEquals(emoji.repeat(64), cut)
        assertEquals(64, cut.codePointCount(0, cut.length))
    }

    @Test
    fun emptyFallsBackToTheId() {
        assertEquals("desk-1", requireNotNull(parseOffer(link(""))).name)
        assertEquals("desk-1", displayName(" \n‮​ ", "desk-1"))
    }
}
