package dev.navide.mobile.e2e

import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test

/** The vector file missing from the test classpath is a failure, never a skip. */
class MobileE2eVectorFileTest {
    @Test
    fun theVectorFileIsOnTheClasspathAndPinned() {
        val b = javaClass.classLoader!!.getResourceAsStream(MobileE2eVectorsTest.VECTOR_FILE)?.readBytes()
        assertNotNull("${MobileE2eVectorsTest.VECTOR_FILE} is not on the test classpath", b)
        assertEquals(MobileE2eVectorsTest.PINNED_SHA256, hex(sha256(b!!)))
    }
}
