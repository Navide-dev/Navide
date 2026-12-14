package dev.navide.mobile.connection

private val PAIR_ERRORS = mapOf(
    "rate_limited" to PairErrorCode.RateLimited,
    "invalid_code" to PairErrorCode.InvalidCode,
    "expired" to PairErrorCode.Expired,
    "desktop_offline" to PairErrorCode.DesktopOffline,
)

/**
 * An error frame as a pairing failure. `expired` after the request was
 * accepted means nobody answered it on the computer, not a stale code.
 */
fun pairErrorCode(code: String?, accepted: Boolean): PairErrorCode {
    val mapped = PAIR_ERRORS[code] ?: PairErrorCode.Network
    return if (mapped == PairErrorCode.Expired && accepted) PairErrorCode.TimedOut else mapped
}
