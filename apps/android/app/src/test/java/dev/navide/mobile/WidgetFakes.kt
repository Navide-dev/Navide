package dev.navide.mobile

import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.WidgetContentKey
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.hkdf32
import dev.navide.mobile.widgets.widgetDataKeyAad
import dev.navide.mobile.widgets.widgetDataKeyNoticeMessage
import dev.navide.mobile.widgets.widgetEnvelopeAad
import dev.navide.mobile.widgets.widgetGrantByMessage
import dev.navide.mobile.widgets.widgetKVInfo
import dev.navide.mobile.widgets.widgetKeyGrantMessage
import dev.navide.mobile.widgets.widgetKeyInfo
import dev.navide.mobile.widgets.widgetSignedMessage
import dev.navide.mobile.widgets.x25519
import dev.navide.mobile.widgets.x25519Public
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters

// Fakes for the widget sync tests: a computer and relay that seal and sign
// what the phone receives, with every key made at run time.

internal val testRandom = SecureRandom()
internal fun randomBytes(n: Int) = ByteArray(n).also(testRandom::nextBytes)

internal fun seal(key: ByteArray, plain: ByteArray, aad: String): Pair<String, String> {
    val nonce = randomBytes(12)
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
    cipher.updateAAD(utf8(aad))
    return toBase64Url(nonce) to toBase64Url(cipher.doFinal(plain))
}

/**
 * A computer of the account at epoch [ke] with content key [k]. Computers of
 * one account share [account], the account signing key derived from R.
 */
internal class FakeComputer(val deviceId: String = "dev-1", val account: PhoneKeys = PhoneKeys(randomBytes(32))) {
    val signer = PhoneKeys(randomBytes(32))
    /** The computer's widget key-exchange key, which its cert (`grantBy`) signs too. */
    val exchangePub: String = toBase64Url(x25519Public(randomBytes(32)))
    var ke = 1L
    var k = randomBytes(32)
    var dataPriv: ByteArray = X25519PrivateKeyParameters(testRandom).encoded
    val accountSignPub get() = account.publicKey
    val desktop get() = PairedDesktop(deviceId, "Studio Mac", signer.publicKey)
    val key get() = WidgetContentKey.of(k)!!

    /** What the phone keeps after a grant from this computer at its epoch. */
    val record get() = WidgetKeyRecord(toBase64Url(k), ke, accountSignPub)

    /** A new K and data key pair at the next epoch, as the rotating computer makes them. */
    fun rotate(): FakeComputer {
        ke += 1
        k = randomBytes(32)
        dataPriv = X25519PrivateKeyParameters(testRandom).encoded
        return this
    }

    /** Takes over [other]'s current epoch keys, as a computer that reads the new keyring. */
    fun follow(other: FakeComputer): FakeComputer {
        ke = other.ke
        k = other.k.copyOf()
        dataPriv = other.dataPriv.copyOf()
        return this
    }

    fun envelope(
        id: String,
        kind: String,
        rev: Long,
        body: String,
        agent: String = "release · codex",
        wid: String? = null,
        signAgent: String? = null,
        by: String? = null,
        signWith: PhoneKeys = signer,
        ke: Long = this.ke,
        signKe: Long = ke,
    ): JsonObject {
        val w = wid ?: key.hid("widget:$id")
        val b = by ?: deviceId
        val sig = signWith.sign(widgetSignedMessage(b, w, signKe, kind, rev, body, signAgent ?: agent))
        val payload = buildJsonObject {
            put("id", id)
            put("body", body)
            put("by", b)
            put("agent", agent)
            put("sig", sig)
        }
        val (nonce, ct) = seal(k, utf8(payload.toString()), widgetEnvelopeAad(w, ke, kind, rev))
        return buildJsonObject {
            put("wid", w)
            put("ke", ke)
            put("kind", kind)
            put("rev", rev)
            put("nonce", nonce)
            put("ct", ct)
        }
    }

    val dataKey: JsonObject
        get() {
            val pub = toBase64Url(x25519Public(dataPriv))
            val (nonce, ct) = seal(k, dataPriv, widgetDataKeyAad(ke, pub))
            return buildJsonObject {
                put("ke", ke)
                put("pub", pub)
                put("nonce", nonce)
                put("ct", ct)
            }
        }

    /** `{ke, pub, sig}` for this epoch's data public key, signed by [signWith] (the account signing key). */
    /** This computer's cert for the account at [ke]: `{deviceId, signingKey, xpub, sig}`, signed by [certifyWith]. */
    fun cert(ke: Long = this.ke, certifyWith: PhoneKeys = account): JsonObject = buildJsonObject {
        put("deviceId", deviceId)
        put("signingKey", signer.publicKey)
        put("xpub", exchangePub)
        put("sig", certifyWith.sign(widgetGrantByMessage(ke, deviceId, signer.publicKey, exchangePub)))
    }

    fun dataKeyNotice(signWith: PhoneKeys = account, ke: Long = this.ke): JsonObject {
        val pub = toBase64Url(x25519Public(dataPriv))
        return buildJsonObject {
            put("ke", ke)
            put("pub", pub)
            put("sig", signWith.sign(widgetDataKeyNoticeMessage(ke, pub)))
        }
    }

    /** What an outside writer does: it holds only the data public key and the kid. */
    fun value(name: String, rev: Long, json: String): JsonObject {
        val kid = key.hid(name)
        val eph = X25519PrivateKeyParameters(testRandom).encoded
        val info = widgetKVInfo(kid, rev)
        val (nonce, ct) = seal(hkdf32(x25519(eph, x25519Public(dataPriv))!!, info), utf8(json), info)
        return buildJsonObject {
            put("kid", kid)
            put("ke", ke)
            put("rev", rev)
            put("epk", toBase64Url(x25519Public(eph)))
            put("nonce", nonce)
            put("ct", ct)
        }
    }

    /** The computer's answer to mobile.widgetKey.request. */
    fun grant(
        request: JsonObject,
        phoneId: String,
        signWith: PhoneKeys = signer,
        ke: Long = this.ke,
        accountSignPub: String = this.accountSignPub,
        removed: List<String> = emptyList(),
    ): JsonObject = grantFrame(request.s("reqId"), request.s("xpub"), phoneId, ke, accountSignPub, signWith, grantBy = null, removed)

    /**
     * A grant a rotation made ahead of time for the phone with [xpub]: `reqId`
     * `rotate:<ke>`, signed by [signWith], with `grantBy` signed by [certifyWith]
     * certifying [certifiedKey].
     */
    fun rotationGrant(
        xpub: String,
        phoneId: String,
        ke: Long = this.ke,
        reqId: String = "rotate:$ke",
        signWith: PhoneKeys = signer,
        certifyWith: PhoneKeys = account,
        certifiedKey: String = signer.publicKey,
        certifiedDevice: String = deviceId,
        certifiedXpub: String = exchangePub,
        accountSignPub: String = this.accountSignPub,
        removed: List<String> = emptyList(),
    ): JsonObject {
        val grantBy = buildJsonObject {
            put("deviceId", certifiedDevice)
            put("signingKey", certifiedKey)
            put("xpub", certifiedXpub)
            put("sig", certifyWith.sign(widgetGrantByMessage(ke, certifiedDevice, certifiedKey, certifiedXpub)))
        }
        return grantFrame(reqId, xpub, phoneId, ke, accountSignPub, signWith, grantBy, removed)
    }

    private fun grantFrame(
        reqId: String,
        xpub: String,
        phoneId: String,
        ke: Long,
        accountSignPub: String,
        signWith: PhoneKeys,
        grantBy: JsonObject?,
        removed: List<String>,
    ): JsonObject {
        val eph = X25519PrivateKeyParameters(testRandom).encoded
        val info = widgetKeyInfo(phoneId, reqId, ke)
        val (nonce, ct) = seal(hkdf32(x25519(eph, fromBase64Url(xpub))!!, info), k, info)
        val epk = toBase64Url(x25519Public(eph))
        val sig = signWith.sign(widgetKeyGrantMessage(deviceId, phoneId, reqId, xpub, epk, ke, nonce, ct, accountSignPub, removed))
        return buildJsonObject {
            put("type", "mobile.widgetKey")
            put("reqId", reqId)
            put("deviceId", deviceId)
            put("ke", ke)
            put("epk", epk)
            put("nonce", nonce)
            put("ct", ct)
            put("sig", sig)
            put("accountSignPub", accountSignPub)
            put("removed", JsonArray(removed.map(::JsonPrimitive)))
            if (grantBy != null) put("grantBy", grantBy)
        }
    }
}

internal fun JsonObject.s(key: String) = this[key]!!.jsonPrimitive.content
internal fun JsonObject.l(key: String) = this[key]!!.jsonPrimitive.long

internal fun frame(type: String, cursor: Long, envelopes: List<JsonObject> = emptyList(), vararg extra: Pair<String, JsonElement>) =
    JsonObject(mapOf("type" to JsonPrimitive(type), "cursor" to JsonPrimitive(cursor), "envelopes" to JsonArray(envelopes)) + extra)
