package dev.navide.mobile.crypto

import java.security.SecureRandom

private val random = SecureRandom()

/** 16 random bytes, base64url: pairing nonces, message keys, prompt ids in the demo. */
fun newNonce(): String = toBase64Url(ByteArray(16).also(random::nextBytes))
