package dev.navide.mobile

import dev.navide.mobile.RelaySmokeTest.Desktop
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.PairError
import dev.navide.mobile.connection.PairErrorCode
import dev.navide.mobile.connection.REASON_DESKTOP_TOO_OLD
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.connection.SettingsSetRequest
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.VersionGate
import dev.navide.mobile.connection.desktopTooOld
import dev.navide.mobile.connection.helloFrame
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.checkApproval
import dev.navide.mobile.pairing.codeHash
import dev.navide.mobile.pairing.codeProof
import java.io.File
import java.util.Base64
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * One live run of the version handshake against a local relay: skipped unless
 * NAVIDE_RELAY_SMOKE=1 (address in NAVIDE_RELAY_URL, default
 * ws://127.0.0.1:8790/ws). The phone is the app's own ServerTransport behind
 * its VersionGate, and its own checkApproval; the computers are stand-ins as in
 * [RelaySmokeTest]. A throwaway account is made at run time and deleted at the
 * end. Each step, with the frame it saw (tokens and emails masked), goes to
 * build/version-handshake-smoke.txt.
 */
class VersionHandshakeSmokeTest {
    private val log = mutableListOf<String>()

    private fun step(name: String, ok: Boolean, detail: Any? = null) {
        log += "${if (ok) "PASS" else "FAIL"} $name${if (detail != null) " :: $detail" else ""}"
    }

    private val secretKeys = setOf("token", "accountToken", "credential", "email", "password", "signature", "proof")

    private fun mask(e: JsonElement?): JsonElement? = when (e) {
        is JsonObject -> JsonObject(e.mapValues { (k, v) -> if (k in secretKeys) JsonPrimitive("***") else mask(v)!! })
        is kotlinx.serialization.json.JsonArray -> kotlinx.serialization.json.JsonArray(e.map { mask(it)!! })
        else -> e
    }

    private fun JsonObject.ok() = (this["ok"] as? JsonPrimitive)?.content == "true"
    private fun JsonObject.code() = ((this["error"] as? JsonObject)?.get("code") as? JsonPrimitive)?.content
    private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.content

    private fun waitUntil(ms: Long = 10_000, cond: () -> Boolean): Boolean {
        val end = System.currentTimeMillis() + ms
        while (System.currentTimeMillis() < end) {
            if (cond()) return true
            Thread.sleep(50)
        }
        return cond()
    }

    /** A stand-in computer of the account: its own key, and its auth.hello. */
    private class Computer(val id: String) {
        val fake = FakeComputer(id)
        val boxKey: String = Base64.getEncoder().encodeToString(randomBytes(32))
    }

    private fun hello(d: Desktop, credential: String, c: Computer, extra: JsonObject.() -> JsonObject = { this }): JsonObject {
        val base = buildJsonObject {
            put("credential", credential)
            put("client", "navide-desktop")
            put("deviceId", c.id)
            put("deviceName", "vh smoke ${c.id.takeLast(4)}")
            put("publicKey", c.boxKey)
            put("signPublicKey", Base64.getEncoder().encodeToString(fromBase64Url(c.fake.signer.publicKey)))
        }
        return d.call("auth.hello", base.extra())
    }

    private fun JsonObject.plusFields(vararg kv: Pair<String, JsonElement>) = JsonObject(this + kv)

    /**
     * The same redeem frame ServerTransport.pair sends, on a socket of its own so
     * the relay's `mobile.pair.approved` can be recorded; the frame then goes
     * through the app's own checkApproval, which is what ServerTransport.pair runs.
     */
    private fun rawPair(client: OkHttpClient, url: String, offer: PairOffer, keys: PhoneKeys, d: Desktop, c: Computer): Pair<JsonObject?, Result<Credential>> {
        val phoneNonce = newNonce()
        val approved = CompletableFuture<JsonObject>()
        val ws = client.newWebSocket(
            Request.Builder().url(url).build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    webSocket.send(
                        buildJsonObject {
                            put("type", "mobile.pair.redeem")
                            put("codeHash", codeHash(offer.code))
                            put("proof", codeProof(offer.code, keys.publicKey, phoneNonce))
                            put("desktopId", offer.desktopId)
                            put("phoneKey", keys.publicKey)
                            put("phoneNonce", phoneNonce)
                            put("deviceName", "vh raw phone")
                        }.toString(),
                    )
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    val f = parseFrame(text) ?: return
                    if (f.str("type") == "mobile.pair.approved" || f.str("type") == "error" || f.str("type") == "mobile.pair.rejected") approved.complete(f)
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    approved.completeExceptionally(t)
                }
            },
        )
        try {
            approveNext(d, c, keys.publicKey)
            val f = approved.get(10, TimeUnit.SECONDS)
            if (f.str("type") != "mobile.pair.approved") return f to Result.failure(IllegalStateException("${f.str("type")} ${f.str("code")}"))
            return f to runCatching { checkApproval(offer, keys.publicKey, phoneNonce, f, System.currentTimeMillis()) }
        } finally {
            ws.close(1000, null)
        }
    }

    /** The computer approves the next pairing request for [phoneKey], signing as v1. */
    private fun approveNext(d: Desktop, c: Computer, phoneKey: String) {
        check(waitUntil { d.events.any { it.str("type") == "mobile.pair.request" && it["payload"]!!.jsonObject.str("phoneKey") == phoneKey } }) { "no mobile.pair.request" }
        val req = d.events.first { it.str("type") == "mobile.pair.request" && it["payload"]!!.jsonObject.str("phoneKey") == phoneKey }["payload"]!!.jsonObject
        val phoneNonce = req.str("phoneNonce")!!
        val sig = c.fake.signer.sign(utf8("navide/mobile-approval/v1\n${c.id}\n$phoneKey\n$phoneNonce"))
        val ap = d.call(
            "mobile.pair.approve",
            buildJsonObject { put("requestId", req.str("requestId")); put("phoneKey", phoneKey); put("phoneNonce", phoneNonce); put("signature", sig) },
        )
        step("desktop mobile.pair.approve (${c.id.takeLast(4)})", ap.ok(), ap.code())
    }

    private fun offer(d: Desktop, c: Computer): PairOffer {
        val code = toBase64Url(randomBytes(16))
        val oc = d.call("mobile.offer.create", buildJsonObject { put("codeHash", codeHash(code)); put("expiresAt", System.currentTimeMillis() / 1000 + 120) })
        step("desktop mobile.offer.create (${c.id.takeLast(4)})", oc.ok(), oc.code())
        return PairOffer(desktopId = c.id, desktopKey = c.fake.signer.publicKey, desktopNonce = toBase64Url(randomBytes(16)), code = code)
    }

    @Test
    fun versionHandshakeAgainstTheLocalRelay() {
        assumeTrue(System.getenv("NAVIDE_RELAY_SMOKE") == "1")
        val url = System.getenv("NAVIDE_RELAY_URL") ?: "ws://127.0.0.1:8790/ws"
        // Throwaway, made at run time, never written anywhere.
        val email = "vh-${hex(randomBytes(6))}@example.test"
        val password = "pw-" + hex(randomBytes(12))
        val client = OkHttpClient()
        val c1 = Computer("device-vh-${hex(randomBytes(4))}")
        val c2 = Computer("device-vh-${hex(randomBytes(4))}")
        val sockets = CopyOnWriteArrayList<Desktop>()
        var transport: ServerTransport? = null
        var credential: String? = null
        var deleted = false
        fun open() = Desktop(client, url).also { sockets += it }
        try {
            var d = open()
            val reg = d.call("auth.register", buildJsonObject { put("email", email); put("password", password); put("displayName", "vh smoke") })
            step("desktop auth.register", reg.ok(), reg.code())
            credential = (reg["payload"] as JsonObject).str("token")!!
            val cred0 = credential!!

            // (1) hello with clientVersion and mobileProtocol 1; the phone pairs.
            val h1 = hello(d, cred0, c1) { plusFields("clientVersion" to JsonPrimitive("0.2.59"), "mobileProtocol" to JsonPrimitive(1)) }
            step("1 auth.hello {clientVersion:0.2.59, mobileProtocol:1}", h1.ok(), h1.code())
            val keys1 = PhoneKeys(randomBytes(32))
            val (ap1, res1) = rawPair(client, url, offer(d, c1), keys1, d, c1)
            step(
                "1 mobile.pair.approved carries navideVersion 0.2.59, mobileProtocol 1",
                ap1?.str("navideVersion") == "0.2.59" && ap1?.str("mobileProtocol") == "1",
                mask(ap1),
            )
            var stored: Credential? = null
            res1.onSuccess { stored = it }
            step("1 checkApproval: not too old, approval kept", stored != null, res1.exceptionOrNull()?.let { (it as? PairError)?.code ?: it })
            val cred = stored!!

            // (2) The phone's session: ServerTransport behind the app's VersionGate.
            val t = ServerTransport(url, dev = true).also { transport = it }
            val gate = VersionGate(t)
            val rosters = CopyOnWriteArrayList<List<DesktopRoster>>()
            val events = CopyOnWriteArrayList<TransportEvent>()
            gate.subscribe { e ->
                events += e
                if (e is TransportEvent.Roster) rosters += e.desktops
            }
            gate.connect(listOf(cred), "en")
            val gotRoster = waitUntil { rosters.isNotEmpty() }
            step("2 mobile.hello sent: appVersion=${BuildConfig.VERSION_NAME}, mobileProtocol=1", gotRoster, "roster received=$gotRoster")
            val pv = waitUntil { d.events.any { it.str("type") == "mobile.phone.version" } }
            val pv1 = d.events.lastOrNull { it.str("type") == "mobile.phone.version" }
            val pv1p = pv1?.get("payload") as? JsonObject
            step(
                "2 desktop gets mobile.phone.version {phoneId, appVersion 1.0.0, mobileProtocol 1}",
                pv && pv1p?.str("phoneId") == cred.phoneId && pv1p?.str("appVersion") == "1.0.0" && pv1p?.str("mobileProtocol") == "1",
                mask(pv1),
            )
            val dl = d.call("mobile.devices.list", JsonObject(emptyMap()))
            val row = (dl["payload"] as? JsonObject)?.get("devices")?.jsonArray?.map { it.jsonObject }?.firstOrNull { it.str("phoneId") == cred.phoneId }
            step("2 mobile.devices.list row has appVersion 1.0.0, mobileProtocol 1", row?.str("appVersion") == "1.0.0" && row?.str("mobileProtocol") == "1", mask(dl["payload"] ?: dl["error"]))

            // (3) The roster.
            val r3 = rosters.last().firstOrNull { it.deviceId == c1.id }
            step(
                "3 mobile.roster desktops[] has navideVersion 0.2.59, mobileProtocol 1; not too old",
                r3 != null && r3.navideVersion == "0.2.59" && r3.mobileProtocol == 1 && !desktopTooOld(r3) && c1.id !in gate.tooOld,
                r3,
            )

            // (4) The computer reconnects without mobileProtocol.
            fun reconnect(label: String, extra: JsonObject.() -> JsonObject): JsonObject {
                d.close()
                Thread.sleep(1_500)
                d = open()
                val h = hello(d, cred0, c1, extra)
                step("$label auth.hello", h.ok(), h.code())
                return h
            }
            fun rosterFor(cond: (DesktopRoster?) -> Boolean): Boolean = waitUntil { cond(rosters.lastOrNull()?.firstOrNull { it.deviceId == c1.id }) }
            reconnect("4 reconnect, no mobileProtocol (clientVersion kept from before):") { this }
            val r4ok = rosterFor { it != null && it.mobileProtocol == null }
            val r4 = rosters.last().firstOrNull { it.deviceId == c1.id }
            step("4 mobile.roster drops mobileProtocol; navideVersion still 0.2.59", r4ok && r4?.navideVersion == "0.2.59", r4)
            step("4 the app counts the computer too old while online", r4 != null && desktopTooOld(r4) && c1.id in gate.tooOld, "panes=${r4?.panes?.size} tooOld=${gate.tooOld.contains(c1.id)}")
            val pvAgain = waitUntil { d.events.any { it.str("type") == "mobile.phone.version" } }
            step("4 desktop gets mobile.phone.version again on reconnect", pvAgain, mask(d.events.lastOrNull { it.str("type") == "mobile.phone.version" }))
            val msgKey = "vh-" + hex(randomBytes(6))
            gate.dispatch(DispatchRequest(msgKey, c1.id, "ws", "pane", "hello", DispatchMode.Queue), keys1)
            val held = events.filterIsInstance<TransportEvent.Dispatch>().firstOrNull { it.msgKey == msgKey }
            step("4 dispatch held locally -> Failed desktop_too_old", held?.state == DispatchState.Failed && held?.reason == REASON_DESKTOP_TOO_OLD, held)
            val reqId = "vh-" + hex(randomBytes(4))
            gate.settingsSet(SettingsSetRequest(reqId, c1.id, "general", "theme", "\"light\""), keys1)
            val heldSet = events.filterIsInstance<TransportEvent.RequestError>().firstOrNull { it.reqId == reqId }
            step("4 settingsSet held locally -> RequestError desktop_too_old", heldSet?.code == REASON_DESKTOP_TOO_OLD, heldSet)
            Thread.sleep(800)
            step("4 nothing held reached the desktop", d.events.none { it.str("type") == "mobile.dispatch" || it.str("type") == "mobile.settings.set" }, d.events.map { it.str("type") })

            // (5) Back to mobileProtocol 1.
            reconnect("5 reconnect, mobileProtocol 1:") { plusFields("clientVersion" to JsonPrimitive("0.2.59"), "mobileProtocol" to JsonPrimitive(1)) }
            val r5ok = rosterFor { it?.mobileProtocol == 1 }
            val r5 = rosters.last().firstOrNull { it.deviceId == c1.id }
            step("5 mobile.roster has mobileProtocol 1 again; not too old", r5ok && !desktopTooOld(r5!!) && c1.id !in gate.tooOld, r5)
            val msgKey5 = "vh-" + hex(randomBytes(6))
            gate.dispatch(DispatchRequest(msgKey5, c1.id, "ws", "pane", "hello", DispatchMode.Queue), keys1)
            waitUntil(2_000) { events.filterIsInstance<TransportEvent.Dispatch>().any { it.msgKey == msgKey5 } }
            val sent5 = events.filterIsInstance<TransportEvent.Dispatch>().filter { it.msgKey == msgKey5 }
            step("5 dispatch is no longer held (goes to the relay)", sent5.isNotEmpty() && sent5.none { it.reason == REASON_DESKTOP_TOO_OLD }, sent5)
            waitUntil(3_000) { d.events.any { it.str("type") == "mobile.dispatch" } }
            log += "INFO 5 desktop events after dispatch: ${d.events.map { it.str("type") }}"

            // (6) Malformed computer values count as absent; each after a good one so the roster changes.
            for ((label, bad) in listOf("0" to JsonPrimitive(0), "1001" to JsonPrimitive(1001), "\"1\"" to JsonPrimitive("1"), "1.5" to JsonPrimitive(1.5))) {
                reconnect("6 reconnect, mobileProtocol $label:") { plusFields("mobileProtocol" to bad) }
                val gone = rosterFor { it != null && it.mobileProtocol == null }
                val r6 = rosters.last().firstOrNull { it.deviceId == c1.id }
                step("6 mobileProtocol $label counts as absent: roster without it, too old", gone && c1.id in gate.tooOld, r6)
                reconnect("6 reconnect, mobileProtocol 1 (reset):") { plusFields("mobileProtocol" to JsonPrimitive(1)) }
                rosterFor { it?.mobileProtocol == 1 }
            }
            // Phone side: a mobile.hello with mobileProtocol "1" (a string) is dropped.
            gate.disconnect()
            Thread.sleep(500)
            val mark = d.events.size
            val badHello = JsonObject(parseFrame(helloFrame(cred.phoneId, cred.token, "en"))!! + ("mobileProtocol" to JsonPrimitive("1")))
            val rawPhone = client.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    webSocket.send(badHello.toString())
                }
            })
            val pv6 = waitUntil { d.events.drop(mark).any { it.str("type") == "mobile.phone.version" } }
            val pv6f = d.events.drop(mark).lastOrNull { it.str("type") == "mobile.phone.version" }
            val pv6p = pv6f?.get("payload") as? JsonObject
            step("6 phone mobile.hello mobileProtocol \"1\" -> mobile.phone.version without mobileProtocol", pv6 && pv6p?.containsKey("mobileProtocol") == false && pv6p?.str("appVersion") == "1.0.0", mask(pv6f))
            val dl6 = d.call("mobile.devices.list", JsonObject(emptyMap()))
            val row6 = (dl6["payload"] as? JsonObject)?.get("devices")?.jsonArray?.map { it.jsonObject }?.firstOrNull { it.str("phoneId") == cred.phoneId }
            step("6 mobile.devices.list row without mobileProtocol", row6 != null && !row6.containsKey("mobileProtocol"), mask(row6))
            rawPhone.close(1000, null)
            Thread.sleep(500)
            rosters.clear()
            gate.connect(listOf(cred), "en")
            waitUntil { rosters.isNotEmpty() }
            val pvBack = waitUntil { d.events.drop(mark).any { (it["payload"] as? JsonObject)?.str("mobileProtocol") == "1" && it.str("type") == "mobile.phone.version" } }
            step("6 app reconnects: mobile.phone.version mobileProtocol 1 again", pvBack, mask(d.events.lastOrNull { it.str("type") == "mobile.phone.version" }))

            // (7) A second computer whose hello lacks mobileProtocol.
            val d2 = open()
            val h7 = hello(d2, cred0, c2) { plusFields("clientVersion" to JsonPrimitive("0.2.58")) }
            step("7 second computer auth.hello {clientVersion:0.2.58}, no mobileProtocol", h7.ok(), h7.code())
            val keys7 = PhoneKeys(randomBytes(32))
            val (ap7, res7) = rawPair(client, url, offer(d2, c2), keys7, d2, c2)
            step("7 mobile.pair.approved has navideVersion 0.2.58, no mobileProtocol", ap7?.str("navideVersion") == "0.2.58" && ap7?.containsKey("mobileProtocol") == false, mask(ap7))
            step("7 checkApproval refuses: DesktopTooOld, nothing kept", (res7.exceptionOrNull() as? PairError)?.code == PairErrorCode.DesktopTooOld, res7.exceptionOrNull()?.let { (it as? PairError)?.code ?: it } ?: "kept!")
            // The same through ServerTransport.pair, as the pairing screen runs it.
            val t7 = ServerTransport(url, dev = true)
            val keys7b = PhoneKeys(randomBytes(32))
            val offer7b = offer(d2, c2)
            var stored7: Credential? = null
            val r7b = runCatching {
                runBlocking {
                    val session = withTimeout(10_000) { t7.pair(offer7b, keys7b, "vh phone 3") }
                    approveNext(d2, c2, keys7b.publicKey)
                    withTimeout(10_000) { session.approved.await() }.also { stored7 = it }
                }
            }
            step("7 ServerTransport.pair -> PairError DesktopTooOld, no credential", (r7b.exceptionOrNull() as? PairError)?.code == PairErrorCode.DesktopTooOld && stored7 == null, r7b.exceptionOrNull()?.let { (it as? PairError)?.code ?: it } ?: "kept!")
            t7.disconnect()
            d2.close()

            // (8) Clean up: account.delete from the computer.
            gate.disconnect()
            transport = null
            val del = d.call("account.delete", buildJsonObject { put("password", password) })
            step("8 desktop account.delete", del.ok(), del.code() ?: del["payload"]?.let { "ok" })
            deleted = del.ok()
        } catch (e: Throwable) {
            step("exception", false, e.toString())
        } finally {
            transport?.disconnect()
            val cr = credential
            if (!deleted && cr != null) {
                val r = runCatching {
                    val d = open()
                    hello(d, cr, c1)
                    d.call("account.delete", buildJsonObject { put("password", password) })
                }
                step("clean-up: account.delete (fallback)", r.getOrNull()?.ok() == true, r.getOrNull()?.code() ?: r.exceptionOrNull())
                deleted = r.getOrNull()?.ok() == true
            }
            sockets.forEach { runCatching { it.close() } }
            if (cr != null) {
                // The old credential must no longer work.
                val after = runCatching { hello(open(), cr, c1) }
                step("8 auth.hello with the deleted account's credential is refused", after.getOrNull()?.ok() == false, after.getOrNull()?.code() ?: after.exceptionOrNull())
                sockets.forEach { runCatching { it.close() } }
            }
            client.dispatcher.executorService.shutdown()
            File("build/version-handshake-smoke.txt").writeText(log.joinToString("\n") + "\n")
            println(log.joinToString("\n"))
        }
    }
}
