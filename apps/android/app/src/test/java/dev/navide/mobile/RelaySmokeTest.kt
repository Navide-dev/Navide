package dev.navide.mobile

import dev.navide.mobile.cloud.AccountCloudTransport
import dev.navide.mobile.cloud.CloudAccount
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudException
import dev.navide.mobile.cloud.CloudStore
import dev.navide.mobile.cloud.RelayCloudTransport
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.WidgetRelayEvent
import dev.navide.mobile.widgets.WidgetSyncController
import dev.navide.mobile.widgets.WidgetTicker
import java.io.File
import java.nio.file.Files
import java.util.Base64
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * One live run against a local relay: skipped unless NAVIDE_RELAY_SMOKE=1
 * (address in NAVIDE_RELAY_URL, default ws://127.0.0.1:8790/ws). The phone is
 * the app's own ServerTransport, CloudAccount and widget sync; the computer is
 * a stand-in following the relay's scripts/mobile-widgets.mjs. A throwaway
 * account is made at run time and deleted at the end. Every step and the
 * relay's answer go to build/relay-smoke.txt.
 */
class RelaySmokeTest {
    private val log = mutableListOf<String>()

    private fun step(name: String, ok: Boolean, detail: Any? = null) {
        log += "${if (ok) "PASS" else "FAIL"} $name${if (detail != null) " :: $detail" else ""}"
    }

    /** The computer link's envelope `{id, type, payload}`; anything not answering a call is kept as an event. */
    internal class Desktop(client: OkHttpClient, url: String) {
        private val pending = ConcurrentHashMap<String, CompletableFuture<JsonObject>>()
        val events = CopyOnWriteArrayList<JsonObject>()
        var onEvent: (JsonObject) -> Unit = {}
        private var seq = 0
        private val opened = CompletableFuture<Unit>()
        private val ws: WebSocket = client.newWebSocket(
            Request.Builder().url(url).build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    opened.complete(Unit)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    val m = parseFrame(text) ?: return
                    val id = (m["id"] as? JsonPrimitive)?.content
                    val f = id?.let(pending::remove)
                    if (f != null) {
                        f.complete(m)
                    } else {
                        events += m
                        onEvent(m)
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    opened.completeExceptionally(t)
                }
            },
        )

        init {
            opened.get(10, TimeUnit.SECONDS)
        }

        fun call(type: String, payload: JsonObject): JsonObject {
            val id = "d-${++seq}"
            val f = CompletableFuture<JsonObject>()
            pending[id] = f
            ws.send(buildJsonObject { put("id", id); put("type", type); put("payload", payload) }.toString())
            return f.get(10, TimeUnit.SECONDS)
        }

        fun close() = ws.close(1000, null)
    }

    private class MemoryCloudStore : CloudStore {
        var saved: CloudCredential? = null
        var pending: String? = null
        override fun loadCloudCredential() = saved
        override fun saveCloudCredential(credential: CloudCredential) {
            saved = credential
        }
        override fun clearCloudCredential() {
            saved = null
        }
        override fun loadPendingLogout() = pending
        override fun savePendingLogout(token: String) {
            pending = token
        }
        override fun clearPendingLogout() {
            pending = null
        }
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

    @Test
    fun againstTheLocalRelay() {
        assumeTrue(System.getenv("NAVIDE_RELAY_SMOKE") == "1")
        val url = System.getenv("NAVIDE_RELAY_URL") ?: "ws://127.0.0.1:8790/ws"
        // Throwaway, made at run time, never written anywhere.
        val email = "smoke-${hex(randomBytes(6))}@example.test"
        val password = "pw-" + hex(randomBytes(12))
        val client = OkHttpClient()
        val desktopId = "device-smoke-${hex(randomBytes(4))}"
        val computer = FakeComputer(desktopId)
        var transport: ServerTransport? = null
        var desktop: Desktop? = null
        var deleted = false
        try {
            // The computer: register, hello with its pairing key.
            val d = Desktop(client, url).also { desktop = it }
            val reg = d.call("auth.register", buildJsonObject { put("email", email); put("password", password); put("displayName", "smoke") })
            step("desktop auth.register", reg.ok(), reg.code())
            val credential = (reg["payload"] as JsonObject).str("token")!!
            val hello = d.call(
                "auth.hello",
                buildJsonObject {
                    put("credential", credential)
                    put("client", "navide-desktop")
                    put("deviceId", desktopId)
                    put("deviceName", "smoke desktop")
                    put("publicKey", Base64.getEncoder().encodeToString(randomBytes(32)))
                    put("signPublicKey", Base64.getEncoder().encodeToString(fromBase64Url(computer.signer.publicKey)))
                },
            )
            step("desktop auth.hello", hello.ok(), hello.code())

            // (1) A phone that is not paired: auth.login, then hello with just the account token.
            run {
                val t0 = ServerTransport(url, dev = true)
                val readies0 = CopyOnWriteArrayList<WidgetRelayEvent.Connection>()
                t0.widgets.subscribe { if (it is WidgetRelayEvent.Connection) readies0 += it }
                val store0 = MemoryCloudStore()
                lateinit var acc0: CloudAccount
                acc0 = CloudAccount(AccountCloudTransport(t0.widgets, { t0.paired }, t0::authLogin, t0::connectAccount, { acc0.accountToken }), store0) {}
                val wrong0 = runCatching { runBlocking { acc0.signIn(email, "nope-" + hex(randomBytes(3))) } }.exceptionOrNull()
                step("unpaired auth.login, wrong password -> AUTH_REJECTED (Rejected)", (wrong0 as? CloudException)?.error?.name == "Rejected", (wrong0 as? CloudException)?.error)
                val signed0 = runCatching { runBlocking { acc0.signIn(email, password) } }
                step("unpaired auth.login -> auth.login.result ok, token kept", signed0.isSuccess && store0.saved != null, signed0.exceptionOrNull()?.let { (it as? CloudException)?.error ?: it })
                step(
                    "unpaired mobile.hello {accountToken} -> mobile.ready signedIn:true",
                    readies0.firstOrNull()?.let { it.connected && it.signedIn == true } == true && !t0.paired,
                    readies0.firstOrNull(),
                )
                step("unpaired mobile.account.status (after auth.login) -> mobile.account", signed0.isSuccess, store0.saved?.email == email)
                val wf = runBlocking { RelayCloudTransport(t0.widgets).request(JsonObject(mapOf("type" to JsonPrimitive("mobile.widgets.sync"), "reqId" to JsonPrimitive("u1"), "cursor" to JsonPrimitive(0)))) }
                step("unpaired widget frame -> not_found", wf.str("code") == "not_found", "${wf.str("type")} ${wf.str("code")}")
                val seen = CopyOnWriteArrayList<String>()
                val stopSeen = t0.widgets.subscribe { seen += it.toString() }
                val pf = runCatching { runBlocking { RelayCloudTransport(t0.widgets, timeoutMs = 5_000).request(JsonObject(mapOf("type" to JsonPrimitive("mobile.pair.redeem"), "reqId" to JsonPrimitive("u2")))) } }
                stopSeen()
                step(
                    "unpaired pairing frame -> unsupported",
                    pf.getOrNull()?.str("code") == "unsupported",
                    pf.getOrNull()?.let { "${it.str("type")} ${it.str("code")}" } ?: "no answer with reqId u2; events: $seen; connected after: ${t0.widgets.connected}",
                )
                runBlocking { acc0.signOut() }
                step("unpaired mobile.account.logout -> loggedOut (nothing pending)", !acc0.signedIn && store0.pending == null)
                t0.disconnect()
            }

            // Pairing: the app's own redeem; the computer approves with its key.
            val code = toBase64Url(randomBytes(16))
            val offer = PairOffer(desktopId = desktopId, desktopKey = computer.signer.publicKey, desktopNonce = toBase64Url(randomBytes(16)), code = code)
            val oc = d.call("mobile.offer.create", buildJsonObject { put("codeHash", hex(sha256(utf8(code)))); put("expiresAt", System.currentTimeMillis() / 1000 + 120) })
            step("desktop mobile.offer.create", oc.ok(), oc.code())
            val t = ServerTransport(url, dev = true).also { transport = it }
            val phoneKeys = PhoneKeys(randomBytes(32))
            val cred = runBlocking {
                val session = withTimeout(10_000) { t.pair(offer, phoneKeys, "smoke phone") }
                waitUntil { d.events.any { it.str("type") == "mobile.pair.request" } }
                val req = d.events.first { it.str("type") == "mobile.pair.request" }["payload"]!!.jsonObject
                val phoneNonce = req.str("phoneNonce")!!
                val sig = computer.signer.sign(utf8("navide/mobile-approval/v1\n$desktopId\n${phoneKeys.publicKey}\n$phoneNonce"))
                val ap = d.call(
                    "mobile.pair.approve",
                    buildJsonObject { put("requestId", req.str("requestId")); put("phoneKey", phoneKeys.publicKey); put("phoneNonce", phoneNonce); put("signature", sig) },
                )
                step("desktop mobile.pair.approve", ap.ok(), ap.code())
                withTimeout(10_000) { session.approved.await() }
            }
            step("phone pairing (mobile.pair.approved, signature checked)", true, "phoneId ${cred.phoneId}")

            // The phone's session, with its account frames and widget frames.
            val relay = t.widgets
            val frames = CopyOnWriteArrayList<JsonObject>()
            val readies = CopyOnWriteArrayList<WidgetRelayEvent.Connection>()
            relay.subscribe { e ->
                when (e) {
                    is WidgetRelayEvent.Frame -> frames += e.frame
                    is WidgetRelayEvent.Connection -> if (e.connected) readies += e
                }
            }
            val store = MemoryCloudStore()
            val account = CloudAccount(RelayCloudTransport(relay), store) {}
            t.accountToken = { account.accountToken }
            t.connect(listOf(cred), "en")
            step("mobile.hello -> mobile.ready", waitUntil { relay.connected }, "signedIn=${readies.firstOrNull()?.signedIn}")

            val cloud = RelayCloudTransport(relay)
            fun ask(vararg fields: Pair<String, Any>): JsonObject = runBlocking {
                cloud.request(
                    JsonObject(
                        mapOf("reqId" to JsonPrimitive("s" + hex(randomBytes(6)))) +
                            fields.associate { (k, v) -> k to (v as? JsonObject ?: if (v is Number) JsonPrimitive(v) else JsonPrimitive(v.toString())) },
                    ),
                )
            }
            val so = ask("type" to "mobile.widgets.sync", "cursor" to 0)
            step("sync before sign-in -> signed_out", so.str("code") == "signed_out", "${so.str("type")} ${so.str("code")}")

            val wrong = runCatching { runBlocking { account.signIn(email, "nope-" + hex(randomBytes(3))) } }.exceptionOrNull()
            step("mobile.account.login, wrong password -> auth_rejected (Rejected)", (wrong as? CloudException)?.error?.name == "Rejected", (wrong as? CloudException)?.error)
            runBlocking { account.signIn(email, password) }
            step("mobile.account.login + mobile.account.status", account.signedIn && store.saved?.email == email, "token kept: ${store.saved?.token?.isNotEmpty()}")
            step("mobile.widgets.quota after sign-in", waitUntil(3_000) { frames.any { it.str("type") == "mobile.widgets.quota" } }, frames.lastOrNull { it.str("type") == "mobile.widgets.quota" })

            // The computer publishes: keys for epoch 1 and one widget.
            val keys = d.call(
                "widget.keys.put",
                buildJsonObject {
                    put("ke", 1)
                    put("keyring", buildJsonObject { put("ke", 1); put("nonce", toBase64Url(randomBytes(12))); put("ct", toBase64Url(randomBytes(64))) })
                    put("dataKey", computer.dataKey)
                    put("dataKeyNotice", computer.dataKeyNotice())
                },
            )
            step("desktop widget.keys.put (epoch 1)", keys.ok(), keys.code())
            val envelope = computer.envelope("build-status", "def", System.currentTimeMillis(), fixture("valid", "build-status.json").toString(Charsets.UTF_8))
            val put = d.call("widget.put", buildJsonObject { put("envelope", envelope) })
            step("desktop widget.put", put.ok(), put.code() ?: put["payload"])

            // The computer answers the phone's key request with a grant.
            d.onEvent = { e ->
                if (e.str("type") == "mobile.widgetKey.request") {
                    val p = e["payload"]!!.jsonObject
                    val grant = computer.grant(p, p.str("phoneId")!!)
                    val payload = JsonObject(grant - "type" - "deviceId" + ("phoneId" to p["phoneId"]!!))
                    Thread { log += "desktop mobile.widgetKey -> ${d.call("mobile.widgetKey", payload).let { it.code() ?: it["payload"] }}" }.start()
                }
            }
            val dir = Files.createTempDirectory("relay-smoke").toFile()
            val exchange = org.bouncycastle.crypto.params.X25519PrivateKeyParameters(testRandom).encoded
            val sync = AgentWidgetSync(AgentWidgetStore(dir), cred.phoneId, { cred.desktops }, phoneKeys::sign, { null }, {}, { exchange }, accountComputers = { cred.desktops })
            val control = WidgetSyncController(relay, WidgetTicker { _, _ -> {} })
            relay.subscribe(control::onEvent)
            control.start(sync)
            val gotKey = waitUntil { sync.epoch == 1L }
            val keyAnswer = frames.lastOrNull { it.str("type") == "mobile.widgetKey" || (it.str("type") == "error" && frames.none { f -> f.str("type") == "mobile.widgetKey" }) }
            step("mobile.widgetKey.request -> mobile.widgetKey (K opened)", gotKey, keyAnswer?.let { "${it.str("type")} ${it.str("code") ?: "deviceId=" + it.str("deviceId")}" })
            if (gotKey) {
                val shown = waitUntil { AgentWidgetStore(dir).held().any { it.id == "build-status" } }
                step("mobile.widgets.sync (reset from 0) -> envelope opened, signature checked, widget held", shown, "cursor ${sync.state.cursor}")
                val second = d.call("widget.put", buildJsonObject { put("envelope", computer.envelope("weekly-tokens", "def", System.currentTimeMillis(), fixture("valid", "weekly-chart.json").toString(Charsets.UTF_8))) })
                step("second widget.put -> mobile.widgets.changed applied", second.ok() && waitUntil { AgentWidgetStore(dir).held().any { it.id == "weekly-tokens" } }, second.code())

                // (2) A P3 rotation by the computer, to epoch 2.
                val begin = d.call("widget.rotate.begin", buildJsonObject { put("ke", 2) })
                step("widget.rotate.begin {ke:2}", begin.ok(), begin.code() ?: begin["payload"])
                val before = frames.size
                control.remove("weekly-tokens")
                val refused = waitUntil(5_000) { frames.drop(before).any { it.str("type") == "error" && it.str("code") == "rotating" } }
                step("mobile.widget.remove during the rotation -> rotating", refused, frames.drop(before).firstOrNull { it.str("type") == "error" || it.str("type") == "mobile.widget.remove.accepted" })
                val rev = System.currentTimeMillis() + 1
                computer.rotate()
                val staged = listOf(
                    computer.envelope("build-status", "def", rev, fixture("valid", "build-status.json").toString(Charsets.UTF_8)),
                    computer.envelope("weekly-tokens", "def", rev, fixture("valid", "weekly-chart.json").toString(Charsets.UTF_8)),
                )
                val stage = d.call("widget.rotate.stage", buildJsonObject { put("ke", 2); put("envelopes", kotlinx.serialization.json.JsonArray(staged)) })
                step("widget.rotate.stage (2 def envelopes at ke 2)", stage.ok(), stage.code() ?: stage["payload"])
                val xpub = toBase64Url(dev.navide.mobile.widgets.x25519Public(exchange))
                val grant = computer.rotationGrant(xpub, cred.phoneId).let { JsonObject(it - "type" - "deviceId") }
                val commit = d.call(
                    "widget.rotate.commit",
                    buildJsonObject {
                        put("ke", 2)
                        put("keyring", buildJsonObject { put("ke", 2); put("nonce", toBase64Url(randomBytes(12))); put("ct", toBase64Url(randomBytes(64))) })
                        put("dataKey", computer.dataKey)
                        put("dataKeyNotice", computer.dataKeyNotice())
                        put("grants", kotlinx.serialization.json.JsonArray(listOf(buildJsonObject { put("phoneId", cred.phoneId); put("grant", grant) })))
                        put("counts", buildJsonObject { put("envelopes", 2); put("values", 0) })
                    },
                )
                step("widget.rotate.commit", commit.ok(), commit.code()?.let { "$it ${commit["error"]}" } ?: commit["payload"])
                val moved = waitUntil { sync.epoch == 2L }
                val rotGrant = frames.lastOrNull { it.str("type") == "mobile.widgetKey" }
                step("phone gets mobile.widgetKey reqId rotate:2 and moves to ke 2", moved && rotGrant?.str("reqId") == "rotate:2", "reqId=${rotGrant?.str("reqId")} epoch=${sync.epoch}")
                val retried = waitUntil { sync.state.pendingRemovals.isEmpty() && frames.any { it.str("type") == "mobile.widget.remove.accepted" } }
                step("the removal refused while rotating, sealed again under K2 -> accepted", retried, frames.lastOrNull { it.str("type") == "mobile.widget.remove.accepted" })
                val afterReset = waitUntil { AgentWidgetStore(dir).held().map { it.id } == listOf("build-status") }
                step("reset sync after the change-over -> widgets at ke 2 (build-status kept, weekly-tokens removed)", afterReset, AgentWidgetStore(dir).held().map { it.id })
                val stale = ask(
                    "type" to "mobile.widget.remove",
                    "envelope" to buildJsonObject {
                        put("wid", toBase64Url(randomBytes(32))); put("ke", 1); put("kind", "removed"); put("rev", System.currentTimeMillis())
                        put("nonce", toBase64Url(randomBytes(12))); put("ct", toBase64Url(randomBytes(100)))
                    },
                )
                step("old-epoch removal after the commit -> stale_key", stale.str("code") == "stale_key", "${stale.str("type")} ${stale.str("code")} ke=${stale["ke"]} notice=${stale["dataKeyNotice"] != null}")
                // The reset sync stops the grant being sent again on the next ready.
                t.disconnect()
                waitUntil(3_000) { !relay.connected }
                val mark = frames.size
                t.connect(listOf(cred), "en")
                waitUntil { relay.connected }
                Thread.sleep(1_500)
                step("next ready: no rotate:2 grant sent again", frames.drop(mark).none { it.str("type") == "mobile.widgetKey" }, frames.drop(mark).map { it.str("type") })

                control.remove("build-status")
                val accepted = waitUntil { sync.state.pendingRemovals.isEmpty() }
                step("mobile.widget.remove (sealed by the phone) -> accepted", accepted, frames.lastOrNull { it.str("type") == "mobile.widget.remove.accepted" || it.str("type") == "error" })
                val removedOnDesktop = waitUntil(5_000) { d.events.any { it.str("type") == "widget.removed" } }
                step("computer gets widget.removed", removedOnDesktop)
            } else {
                val raw = ask("type" to "mobile.widgets.sync", "cursor" to 0)
                step("mobile.widgets.sync (raw) -> envelope received", raw["envelopes"]?.jsonArray?.size == 1, "${raw.str("type")} ${raw.str("code")} cursor=${raw["cursor"]}")
            }
            val ghost = ask(
                "type" to "mobile.widget.remove",
                "envelope" to buildJsonObject {
                    put("wid", toBase64Url(randomBytes(32))); put("ke", sync.epoch.coerceAtLeast(1)); put("kind", "removed"); put("rev", System.currentTimeMillis())
                    put("nonce", toBase64Url(randomBytes(12))); put("ct", toBase64Url(randomBytes(100)))
                },
            )
            step("mobile.widget.remove for a wid not stored -> accepted", ghost.str("type") == "mobile.widget.remove.accepted", "${ghost.str("type")} ${ghost.str("code")}")
            val fat = ask(
                "type" to "mobile.widget.remove",
                "envelope" to buildJsonObject {
                    put("wid", toBase64Url(randomBytes(32))); put("ke", sync.epoch.coerceAtLeast(1)); put("kind", "removed"); put("rev", System.currentTimeMillis())
                    put("nonce", toBase64Url(randomBytes(12))); put("ct", toBase64Url(randomBytes(4200)))
                },
            )
            step("mobile.widget.remove with ct over 4 KiB -> bad_request", fat.str("code") == "bad_request", "${fat.str("type")} ${fat.str("code")}")
            val st = ask("type" to "mobile.account.status")
            step("mobile.account.status -> mobile.account without token", st.str("type") == "mobile.account" && "token" !in st, st.keys)

            // Reconnect: the token rides in mobile.hello.
            t.disconnect()
            waitUntil(3_000) { !relay.connected }
            readies.clear()
            t.connect(listOf(cred), "en")
            step("reconnect: mobile.hello with accountToken -> ready signedIn:true", waitUntil { readies.isNotEmpty() } && readies.first().signedIn == true, "signedIn=${readies.firstOrNull()?.signedIn}")

            runBlocking { account.signOut() }
            step("mobile.account.logout -> loggedOut (nothing pending)", !account.signedIn && store.pending == null)
            val after = ask("type" to "mobile.widgets.sync", "cursor" to 0)
            step("sync after logout -> signed_out", after.str("code") == "signed_out", "${after.str("type")} ${after.str("code")}")

            // Clean up the throwaway account.
            val mark = frames.size
            val relogin = runCatching { runBlocking { account.signIn(email, password) } }
            step(
                "mobile.account.login again (paired, after logout)",
                relogin.isSuccess,
                relogin.exceptionOrNull()?.let { "${(it as? CloudException)?.error} connected=${relay.connected} frames=${frames.drop(mark).map { JsonObject(it - "token" - "email") }}" },
            )
            if (relogin.isSuccess) {
                val del = runCatching { runBlocking { account.deleteAccount(password) } }
                step("mobile.account.delete -> deleted", del.isSuccess && !account.signedIn, del.exceptionOrNull()?.let { (it as? CloudException)?.error })
                deleted = del.isSuccess
            }
        } catch (e: Throwable) {
            step("exception", false, e.toString())
        } finally {
            transport?.disconnect()
            if (!deleted) {
                // Fallback: delete the throwaway account through a session of its own.
                val t2 = ServerTransport(url, dev = true)
                val store2 = MemoryCloudStore()
                lateinit var acc2: CloudAccount
                acc2 = CloudAccount(AccountCloudTransport(t2.widgets, { t2.paired }, t2::authLogin, t2::connectAccount, { acc2.accountToken }), store2) {}
                val r = runCatching { runBlocking { acc2.signIn(email, password); acc2.deleteAccount(password) } }
                step("clean-up: unpaired auth.login + mobile.account.delete -> deleted", r.isSuccess, r.exceptionOrNull()?.let { (it as? CloudException)?.error ?: it })
                t2.disconnect()
            }
            desktop?.close()
            client.dispatcher.executorService.shutdown()
            File("build/relay-smoke.txt").writeText(log.joinToString("\n") + "\n")
            println(log.joinToString("\n"))
        }
    }
}
