package dev.navide.mobile

import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.widgets.AgentWidgetMeta
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.WidgetContentKey
import dev.navide.mobile.widgets.WidgetEnvelope
import dev.navide.mobile.widgets.WidgetEnvelopeCheck
import dev.navide.mobile.widgets.hkdf32
import dev.navide.mobile.widgets.openWidgetEnvelope
import dev.navide.mobile.widgets.widgetEnvelopeAad
import dev.navide.mobile.widgets.widgetKVInfo
import dev.navide.mobile.widgets.widgetKeyGrantMessage
import dev.navide.mobile.widgets.widgetKeyInfo
import dev.navide.mobile.widgets.widgetKeyRequestMessage
import dev.navide.mobile.widgets.WIDGET_REV_AHEAD_MS
import dev.navide.mobile.widgets.widgetOpen
import dev.navide.mobile.widgets.widgetSignedMessage
import dev.navide.mobile.widgets.x25519
import dev.navide.mobile.widgets.x25519Public
import java.io.File
import java.nio.file.Files
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private val random = SecureRandom()
private fun randomBytes(n: Int) = ByteArray(n).also(random::nextBytes)

private fun seal(key: ByteArray, plain: ByteArray, aad: String): Pair<String, String> {
    val nonce = randomBytes(12)
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
    cipher.updateAAD(utf8(aad))
    return toBase64Url(nonce) to toBase64Url(cipher.doFinal(plain))
}

/** A fake computer and relay: everything the computer would seal and sign, with keys made at run time. */
private class FakeComputer {
    val deviceId = "dev-1"
    val signer = PhoneKeys(randomBytes(32))
    val k = randomBytes(32)
    val dataPriv = X25519PrivateKeyParameters(random).encoded
    val desktop get() = PairedDesktop(deviceId, "Studio Mac", signer.publicKey)
    val key get() = WidgetContentKey.of(k)!!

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
    ): JsonObject {
        val w = wid ?: key.hid("widget:$id")
        val b = by ?: deviceId
        val sig = signWith.sign(widgetSignedMessage(b, w, kind, rev, body, signAgent ?: agent))
        val payload = buildJsonObject {
            put("id", id)
            put("body", body)
            put("by", b)
            put("agent", agent)
            put("sig", sig)
        }
        val (nonce, ct) = seal(k, utf8(payload.toString()), widgetEnvelopeAad(w, kind, rev))
        return buildJsonObject {
            put("wid", w)
            put("kind", kind)
            put("rev", rev)
            put("nonce", nonce)
            put("ct", ct)
        }
    }

    val dataKey: JsonObject
        get() {
            val pub = toBase64Url(x25519Public(dataPriv))
            val (nonce, ct) = seal(k, dataPriv, "navide/widget-datakey/v1\n$pub")
            return buildJsonObject {
                put("pub", pub)
                put("nonce", nonce)
                put("ct", ct)
            }
        }

    /** What an outside writer does: it holds only the data public key and the kid. */
    fun value(name: String, rev: Long, json: String): JsonObject {
        val kid = key.hid(name)
        val eph = X25519PrivateKeyParameters(random).encoded
        val info = widgetKVInfo(kid, rev)
        val (nonce, ct) = seal(hkdf32(x25519(eph, x25519Public(dataPriv))!!, info), utf8(json), info)
        return buildJsonObject {
            put("kid", kid)
            put("rev", rev)
            put("epk", toBase64Url(x25519Public(eph)))
            put("nonce", nonce)
            put("ct", ct)
        }
    }

    /** The computer's answer to mobile.widgetKey.request. */
    fun grant(request: JsonObject, phoneId: String, signWith: PhoneKeys = signer): JsonObject {
        val reqId = request.s("reqId")
        val xpub = request.s("xpub")
        val eph = X25519PrivateKeyParameters(random).encoded
        val info = widgetKeyInfo(phoneId, reqId)
        val (nonce, ct) = seal(hkdf32(x25519(eph, fromBase64Url(xpub))!!, info), k, info)
        val epk = toBase64Url(x25519Public(eph))
        val sig = signWith.sign(widgetKeyGrantMessage(deviceId, phoneId, reqId, xpub, epk, nonce, ct))
        return buildJsonObject {
            put("type", "mobile.widgetKey")
            put("reqId", reqId)
            put("deviceId", deviceId)
            put("epk", epk)
            put("nonce", nonce)
            put("ct", ct)
            put("sig", sig)
        }
    }
}


private fun JsonObject.s(key: String) = this[key]!!.jsonPrimitive.content
private fun JsonObject.l(key: String) = this[key]!!.jsonPrimitive.long

private fun frame(type: String, cursor: Long, envelopes: List<JsonObject> = emptyList(), vararg extra: Pair<String, JsonElement>) =
    JsonObject(mapOf("type" to JsonPrimitive(type), "cursor" to JsonPrimitive(cursor), "envelopes" to JsonArray(envelopes)) + extra)

class WidgetEnvelopeTest {
    private val dir: File = Files.createTempDirectory("widget-sync").toFile()
    private val computer = FakeComputer()
    private val phone = PhoneKeys(randomBytes(32))
    private var savedKey: ByteArray? = null

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun fixture(name: String) = fixture("valid", "$name.json").toString(Charsets.UTF_8)

    private fun sync(key: ByteArray? = null) = AgentWidgetSync(
        AgentWidgetStore(dir),
        phoneId = "phone-1",
        desktops = { listOf(computer.desktop) },
        sign = phone::sign,
        loadKey = { key },
        saveKey = { savedKey = it },
        now = { 1_797_000_000_000 },
    )

    private fun held(s: AgentWidgetSync) = s.store.held().map { it.id }.sorted()

    @Test
    fun hashedIdsDependOnTheKeyAndTheName() {
        val a = computer.key
        val b = WidgetContentKey.of(randomBytes(32))!!
        assertEquals(a.hid("widget:ci"), WidgetContentKey.of(computer.k)!!.hid("widget:ci"))
        assertNotEquals(a.hid("widget:ci"), a.hid("kv:ci"))
        assertNotEquals(a.hid("widget:ci"), b.hid("widget:ci"))
        assertEquals(32, fromBase64Url(a.hid("widget:ci")).size)
        assertNull(WidgetContentKey.of(randomBytes(16)))
        assertFalse("the key never shows in logs", a.toString().contains(toBase64Url(computer.k)))
    }

    @Test
    fun thePhoneGetsTheKeyFromAPairedComputerAndThenCatchesUp() {
        val s = sync()
        val out = s.start()
        assertEquals(1, out.size)
        val request = out[0]
        assertEquals("mobile.widgetKey.request", request.s("type"))
        assertEquals("dev-1", request.s("deviceId"))
        val signed = widgetKeyRequestMessage(request.s("reqId"), "phone-1", "dev-1", request.s("xpub"), request.l("sentAt"))
        assertTrue(verify(phone.publicKey, signed, request.s("sig")))

        // A grant signed by anyone but the paired computer is ignored.
        assertTrue(s.handle(computer.grant(request, "phone-1", signWith = PhoneKeys(randomBytes(32)))).isEmpty())
        assertNull(savedKey)
        // So is one for another phone.
        assertTrue(s.handle(computer.grant(request, "phone-2")).isEmpty())

        val next = s.handle(computer.grant(request, "phone-1"))
        assertArrayEquals(computer.k, savedKey)
        assertEquals(listOf("mobile.widgets.sync"), next.map { it.s("type") })
        assertEquals(0L, next[0].l("cursor"))
        // The request is used up.
        assertTrue(s.handle(computer.grant(request, "phone-1")).isEmpty())
    }

    @Test
    fun syncOpensDefinitionsDataAndValues() {
        val s = sync(computer.k)
        s.handle(
            frame(
                "mobile.widgets", 7,
                listOf(
                    computer.envelope("ci-status", "def", 10, fixture("kv-ref")),
                    computer.envelope("build-status", "def", 11, fixture("build-status")),
                    computer.envelope("build-status", "data", 12, """{"data":{"project":"Nightly","done":0.9}}"""),
                ),
                "dataKey" to computer.dataKey,
                "values" to JsonArray(listOf(computer.value("kv:ci/main", 5, """{"branch":"main","state":"Passing","seconds":42}"""))),
            ),
        )
        assertEquals(7L, s.state.cursor)
        assertEquals(listOf("build-status", "ci-status"), held(s))
        val build = widget(s.store.load("build-status"))
        assertEquals(JsonPrimitive("Nightly"), build.data["project"])
        assertEquals(AgentWidgetMeta(by = "dev-1", agent = "release · codex", updatedAt = 12), s.store.meta("build-status"))
        assertEquals(JsonPrimitive("Passing"), (s.store.kvValue("kv:ci/main") as JsonObject)["state"])
        // Nothing secret in the state file.
        val stateText = File(dir, "sync.state").readText()
        assertFalse(stateText.contains(toBase64Url(computer.k)))
        assertFalse(stateText.contains("Passing"))
    }

    @Test
    fun envelopesThatDoNotCheckOutAreDropped() {
        val s = sync(computer.k)
        val body = fixture("build-status")
        s.handle(
            frame(
                "mobile.widgets", 1,
                listOf(
                    // Sealed under another id's wid.
                    computer.envelope("build-status", "def", 1, body, wid = computer.key.hid("widget:other")),
                    // agent changed after signing.
                    computer.envelope("build-status", "def", 1, body, agent = "x", signAgent = "release · codex"),
                    // From a computer this phone has not paired with.
                    computer.envelope("build-status", "def", 1, body, by = "dev-9"),
                    // Signed by a key that is not the paired computer's.
                    computer.envelope("build-status", "def", 1, body, signWith = PhoneKeys(randomBytes(32))),
                ),
            ),
        )
        assertTrue(held(s).isEmpty())
        assertEquals(setOf("dev-9"), s.unknownComputers)
        // Ciphertext changed in transit.
        val tampered = computer.envelope("build-status", "def", 2, body)
        val broken = JsonObject(tampered + ("ct" to JsonPrimitive(toBase64Url(fromBase64Url(tampered.s("ct")).reversedArray()))))
        s.handle(frame("mobile.widgets.changed", 2, listOf(broken)))
        assertTrue(held(s).isEmpty())
        // Under another account's K.
        val other = WidgetContentKey.of(randomBytes(32))!!
        assertEquals(
            WidgetEnvelopeCheck.Rejected,
            openWidgetEnvelope(WidgetEnvelope.from(computer.envelope("build-status", "def", 3, body))!!, other, listOf(computer.desktop)),
        )
        // A body that is not a definition is not kept.
        s.handle(frame("mobile.widgets.changed", 3, listOf(computer.envelope("build-status", "def", 4, """{"v":1,"id":"Bad Id"}"""))))
        assertTrue(held(s).isEmpty())
    }

    @Test
    fun olderRevisionsAndGapsInTheCursor() {
        val s = sync(computer.k)
        val body = fixture("build-status")
        s.handle(frame("mobile.widgets", 1, listOf(computer.envelope("build-status", "def", 20, body))))
        // A change two past the cursor: sync instead of applying.
        val out = s.handle(frame("mobile.widgets.changed", 3, listOf(computer.envelope("build-status", "removed", 30, "{}"))))
        assertEquals(listOf("mobile.widgets.sync"), out.map { it.s("type") })
        assertEquals(1L, out[0].l("cursor"))
        assertEquals(listOf("build-status"), held(s))
        // A removal older than the definition changes nothing.
        s.handle(frame("mobile.widgets.changed", 2, listOf(computer.envelope("build-status", "removed", 19, "{}"))))
        assertEquals(listOf("build-status"), held(s))
        assertEquals(2L, s.state.cursor)
        // A change already seen is ignored.
        assertTrue(s.handle(frame("mobile.widgets.changed", 2)).isEmpty())
        s.handle(frame("mobile.widgets.changed", 3, listOf(computer.envelope("build-status", "removed", 30, "{}"))))
        assertTrue(held(s).isEmpty())
        // And a definition older than the removal does not bring it back.
        s.handle(frame("mobile.widgets.changed", 4, listOf(computer.envelope("build-status", "def", 25, body))))
        assertTrue(held(s).isEmpty())
    }

    @Test
    fun removingOnThePhoneIsSentUntilTheRelayHoldsIt() {
        val s = sync(computer.k)
        s.handle(frame("mobile.widgets", 1, listOf(computer.envelope("build-status", "def", 1, fixture("build-status")))))
        val removed = s.remove("build-status")
        assertNotNull(removed)
        assertTrue(held(s).isEmpty())
        val wid = computer.key.hid("widget:build-status")
        // A `removed` envelope the phone sealed under K and signed, above every rev it holds.
        val envelope = WidgetEnvelope.from(removed!!["envelope"])!!
        assertEquals(wid, envelope.wid)
        assertEquals("removed", envelope.kind)
        assertEquals(1_797_000_000_000, envelope.rev)
        val opened = (openWidgetEnvelope(envelope, computer.key, emptyList()) as WidgetEnvelopeCheck.Opened).envelope
        assertEquals("phone:phone-1", opened.by)
        assertEquals("", opened.agent)
        assertEquals("{}", opened.body)
        // What a computer checks: the phone's pairing-key signature.
        val sig = Json.parseToJsonElement(String(widgetOpen(computer.k, envelope.nonce!!, envelope.ct!!, widgetEnvelopeAad(envelope.wid, "removed", envelope.rev))!!, Charsets.UTF_8)).jsonObject.s("sig")
        assertTrue(verify(phone.publicKey, widgetSignedMessage("phone:phone-1", wid, "removed", envelope.rev, "{}", ""), sig))
        // Not yet accepted: sent again on the next connection, also after a restart.
        val again = sync(computer.k).start()
        assertEquals(listOf("mobile.widget.remove", "mobile.widgets.sync"), again.map { it.s("type") })
        assertEquals(removed.s("reqId"), again[0].s("reqId"))
        s.handle(buildJsonObject {
            put("type", "mobile.widget.remove.accepted")
            put("reqId", removed.s("reqId"))
            put("wid", wid)
        })
        assertEquals(listOf("mobile.widgets.sync"), sync(computer.k).start().map { it.s("type") })
    }

    @Test
    fun theRelaysRemovalMarkerAndAResetDropWidgets() {
        val s = sync(computer.k)
        s.handle(
            frame(
                "mobile.widgets", 1,
                listOf(
                    computer.envelope("build-status", "def", 1, fixture("build-status")),
                    computer.envelope("waiting-panes", "def", 1, fixture("task-list")),
                ),
            ),
        )
        assertEquals(listOf("build-status", "waiting-panes"), held(s))
        // Another phone of the account removed it: sealed under K, by `phone:<phoneId>`.
        val otherPhone = PhoneKeys(randomBytes(32))
        s.handle(frame("mobile.widgets.changed", 2, listOf(computer.envelope("waiting-panes", "removed", 2, "{}", agent = "", by = "phone:phone-2", signWith = otherPhone))))
        assertEquals(listOf("build-status"), held(s))
        // Too far behind: the relay resends everything, and what is not in it goes.
        s.handle(frame("mobile.widgets", 90, listOf(computer.envelope("waiting-panes", "def", 50, fixture("task-list"))), "reset" to JsonPrimitive(true)))
        assertEquals(listOf("waiting-panes"), held(s))
        assertEquals(90L, s.state.cursor)
        // A reset never forgets revisions: it cannot roll a widget back to an older signed version.
        s.handle(
            frame(
                "mobile.widgets", 91,
                listOf(
                    computer.envelope("waiting-panes", "def", 50, fixture("task-list")),
                    computer.envelope("build-status", "def", 1, fixture("build-status")),
                ),
                "reset" to JsonPrimitive(true),
            ),
        )
        assertEquals(listOf("waiting-panes"), held(s))
        assertTrue(s.state.revs.isNotEmpty())
        // Also after a restart: the revisions are kept with the state.
        val later = sync(computer.k)
        later.handle(frame("mobile.widgets", 92, listOf(computer.envelope("build-status", "def", 1, fixture("build-status"))), "reset" to JsonPrimitive(true)))
        assertTrue(held(later).isEmpty())
    }

    @Test
    fun whatTheRelayCouldMakeItselfRemovesNothingAndRecordsNoRev() {
        val s = sync(computer.k)
        val wid = computer.key.hid("widget:build-status")
        s.handle(frame("mobile.widgets", 1, listOf(computer.envelope("build-status", "def", 10, fixture("build-status")))))
        assertEquals(listOf("build-status"), held(s))
        // A removal with no ciphertext, with the largest rev that parses (1e15 and up are dropped).
        val unsigned = buildJsonObject {
            put("wid", wid)
            put("kind", "removed")
            put("rev", 999_999_999_999_999L)
        }
        s.handle(frame("mobile.widgets.changed", 2, listOf(unsigned)))
        assertEquals(listOf("build-status"), held(s))
        assertNull(s.state.revs["$wid/removed"])
        // A phone may only remove: a definition "from a phone" is dropped.
        s.handle(frame("mobile.widgets.changed", 3, listOf(computer.envelope("build-status", "def", 11, fixture("build-status"), by = "phone:phone-2"))))
        assertEquals(10L, s.state.revs["$wid/def"])
        // More than 24 hours ahead of this phone's clock: ignored, even when signed.
        val ahead = 1_797_000_000_000 + WIDGET_REV_AHEAD_MS + 1
        s.handle(frame("mobile.widgets.changed", 4, listOf(computer.envelope("build-status", "removed", ahead, "{}"))))
        assertEquals(listOf("build-status"), held(s))
        assertNull(s.state.revs["$wid/removed"])
        // The computer's next signed updates still apply.
        s.handle(frame("mobile.widgets.changed", 5, listOf(computer.envelope("build-status", "data", 12, """{"data":{"pct":0.9}}"""))))
        assertEquals(12L, s.store.meta("build-status")!!.updatedAt)
        assertEquals(12L, s.state.revs["$wid/data"])
    }

    @Test
    fun anEnvelopeWhoseIdIsNotAWidgetIdIsDropped() {
        val s = sync(computer.k)
        s.handle(frame("mobile.widgets", 1, listOf(computer.envelope("build-status", "def", 1, fixture("build-status")))))
        for (id in listOf("../build-status", "a/b", "Build-Status", "")) {
            val e = WidgetEnvelope.from(computer.envelope(id, "removed", 3, "{}"))!!
            assertEquals(id, WidgetEnvelopeCheck.Rejected, openWidgetEnvelope(e, computer.key, listOf(computer.desktop)))
        }
        s.handle(frame("mobile.widgets.changed", 2, listOf(computer.envelope("../build-status", "removed", 3, "{}"))))
        assertEquals(listOf("build-status"), held(s))
        assertTrue(s.state.ids.values.all { it == "build-status" })
    }

    @Test
    fun nothingIsAppliedBeforeThePhoneHasTheKey() {
        val s = sync()
        s.handle(frame("mobile.widgets", 4, listOf(computer.envelope("build-status", "def", 1, fixture("build-status")))))
        assertEquals(0L, s.state.cursor)
        assertTrue(held(s).isEmpty())
        assertNull(s.remove("build-status"))
    }
}
