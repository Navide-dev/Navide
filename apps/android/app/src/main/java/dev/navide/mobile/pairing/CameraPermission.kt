package dev.navide.mobile.pairing

/**
 * A refused camera request that Android will not prompt for again: it offers no
 * explanation any more ([rationaleAfter] false), so only the app's page in the system
 * settings can allow the camera.
 */
fun cameraBlocked(granted: Boolean, rationaleAfter: Boolean): Boolean = !granted && !rationaleAfter

/**
 * Blocked before the request was even made: no explanation before or after means no
 * prompt was shown, so the tap goes straight on to the system settings.
 */
fun cameraBlockedAlready(granted: Boolean, rationaleBefore: Boolean, rationaleAfter: Boolean): Boolean =
    cameraBlocked(granted, rationaleAfter) && !rationaleBefore
