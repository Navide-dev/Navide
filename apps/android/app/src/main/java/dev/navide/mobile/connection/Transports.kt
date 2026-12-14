package dev.navide.mobile.connection

import dev.navide.mobile.BuildConfig

/**
 * The demo computer is the default. The real server is used only when the
 * build sets a server address (-PnavideServerUrl=wss://…).
 */
fun createTransport(): Transport {
    val url = BuildConfig.NAVIDE_SERVER_URL
    return if (url.isNotEmpty()) ServerTransport(url, dev = BuildConfig.DEBUG) else MockTransport()
}
