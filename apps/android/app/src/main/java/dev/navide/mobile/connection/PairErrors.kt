package dev.navide.mobile.connection

private val PAIR_ERRORS = mapOf(
    "rate_limited" to PairErrorCode.RateLimited,
    "invalid_code" to PairErrorCode.InvalidCode,
    "expired" to PairErrorCode.Expired,
    "desktop_offline" to PairErrorCode.DesktopOffline,
    "phone_limit" to PairErrorCode.PhoneLimit,
)

/**
 * An error frame as a pairing failure. `expired` after the request was
 * accepted means nobody answered it on the computer, not a stale code.
 */
fun pairErrorCode(code: String?, accepted: Boolean): PairErrorCode {
    val mapped = PAIR_ERRORS[code] ?: PairErrorCode.Network
    return if (mapped == PairErrorCode.Expired && accepted) PairErrorCode.TimedOut else mapped
}

/**
 * A declined request. `bad_proof` means the code the phone sent did not match
 * the one on the computer's screen (and that code is now used up): the phone
 * asks for a new one rather than saying the computer turned it down.
 */
fun pairRejectedCode(reason: String?): PairErrorCode =
    if (reason == "bad_proof") PairErrorCode.InvalidCode else PairErrorCode.Rejected
