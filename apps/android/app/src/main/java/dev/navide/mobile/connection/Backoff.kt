package dev.navide.mobile.connection

import kotlin.math.min
import kotlin.math.roundToLong

/** Exponential backoff with full jitter: 1s, 2s, 4s ... capped at 30s. */
fun reconnectDelay(attempt: Int, random: () -> Double = Math::random): Long {
    val ceiling = min(30_000.0, 1_000.0 * (1 shl min(attempt, 5)))
    return (500 + random() * (ceiling - 500)).roundToLong()
}
