package dev.navide.mobile

import dev.navide.mobile.pairing.cameraBlocked
import dev.navide.mobile.pairing.cameraBlockedAlready
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CameraPermissionTest {
    @Test
    fun aRefusalWithNoExplanationLeftIsBlocked() {
        assertTrue(cameraBlocked(granted = false, rationaleAfter = false))
        // Refused once: Android will still ask again.
        assertFalse(cameraBlocked(granted = false, rationaleAfter = true))
        assertFalse(cameraBlocked(granted = true, rationaleAfter = false))
    }

    @Test
    fun aRequestThatShowedNoPromptGoesStraightToSettings() {
        // Blocked earlier: no explanation before or after, and nothing was shown.
        assertTrue(cameraBlockedAlready(granted = false, rationaleBefore = false, rationaleAfter = false))
        // Refused a second time just now: the prompt was shown, the next tap opens the settings.
        assertFalse(cameraBlockedAlready(granted = false, rationaleBefore = true, rationaleAfter = false))
        assertFalse(cameraBlockedAlready(granted = true, rationaleBefore = false, rationaleAfter = false))
    }
}
