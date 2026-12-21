package dev.navide.mobile.connection

/**
 * Only an encrypted connection is accepted. A development build may also use
 * ws:// so it can reach a server running on the developer's own machine.
 */
fun isAllowedServerUrl(url: String, dev: Boolean): Boolean = url.startsWith("wss://") || (dev && url.startsWith("ws://"))
