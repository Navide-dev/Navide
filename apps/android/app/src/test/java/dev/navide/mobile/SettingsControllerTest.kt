package dev.navide.mobile

import dev.navide.mobile.connection.ConfirmAnswerRequest
import dev.navide.mobile.connection.SettingsActionRequest
import dev.navide.mobile.connection.SettingsLink
import dev.navide.mobile.connection.SettingsSetRequest
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.helloFrame
import dev.navide.mobile.connection.helloLocale
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.str
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.ConfirmItem
import dev.navide.mobile.settings.ResultReason
import dev.navide.mobile.settings.RowNote
import dev.navide.mobile.settings.SealedShareUrl
import dev.navide.mobile.settings.SettingsController
import dev.navide.mobile.settings.SettingsStandIn
import dev.navide.mobile.settings.SettingsViewFields
import dev.navide.mobile.settings.SettingsViewVerb
import dev.navide.mobile.settings.ShareUrlContext
import dev.navide.mobile.settings.confirmDigest
import dev.navide.mobile.settings.isShareLink
import dev.navide.mobile.settings.noteKey
import dev.navide.mobile.settings.resultReason
import dev.navide.mobile.settings.sealedShareMessage
import dev.navide.mobile.settings.settingsViewMessage
import dev.navide.mobile.settings.shareUrlInfo
import dev.navide.mobile.settings.shareUrlKey
import dev.navide.mobile.settings.standIn
import dev.navide.mobile.settings.stateBool
import java.util.Locale
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import org.bouncycastle.crypto.agreement.X25519Agreement
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.params.X25519PublicKeyParameters
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SettingsControllerTest {
    private val computer = PhoneKeys(ByteArray(32) { (it + 1).toByte() })
    private val phone = PhoneKeys(ByteArray(32) { (it + 50).toByte() })
    private val credential = Credential("phone-1", "token", listOf(PairedDesktop("dev-1", "Studio", computer.publicKey)))

    private class FakeLink : SettingsLink {
        val lists = mutableListOf<String>()
        val sets = mutableListOf<SettingsSetRequest>()
        val actions = mutableListOf<SettingsActionRequest>()
        val answers = mutableListOf<ConfirmAnswerRequest>()
        override fun settingsList(reqId: String, deviceId: String) { lists += reqId }
        override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) { sets += request }
        override fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys) { actions += request }
        override fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys) { answers += request }
    }

    private val link = FakeLink()
    private var n = 0
    private val control = SettingsController(link, requireSignature = true, onState = {}, newReqId = { "req-${++n}" })

    private val catalogBody = """{"rev":100,"sections":[{"id":"general","label":"General","groups":[{"id":"g","label":"G","items":[""" +
        """{"id":"alerts","label":"Alerts","type":"bool","value":true,"writable":true,"tier":"a"},""" +
        """{"id":"cap","label":"Cap","type":"int","value":4,"writable":true,"tier":"b","min":1,"max":9},""" +
        """{"id":"accounts","label":"Accounts","type":"list","value":null,"writable":true,"tier":"a","reorder":true,""" +
        """"fields":[{"id":"label","label":"Name","type":"text","value":null,"writable":true,"tier":"a","maxLength":40}],""" +
        """"rows":[{"rowId":"r1","label":"One","values":{"label":"One"},"actions":[]},{"rowId":"r2","label":"Two","values":{"label":"Two"},"actions":[]}]},""" +
        """{"id":"share.create","label":"Create share link","type":"action","value":null,"writable":true,"tier":"b","actionId":"share.create",""" +
        """"choices":[{"value":"plan:a","label":"A","kind":"plan","modifiedAt":1}]}]}]}]}"""

    private fun view(verb: SettingsViewVerb, reqId: String, body: String, phoneId: String = "phone-1", signer: PhoneKeys = computer): TransportEvent.SettingsView {
        val signedReqId = if (verb == SettingsViewVerb.Changed) "" else reqId
        val sig = signer.sign(settingsViewMessage(SettingsViewFields(verb, "dev-1", phoneId, signedReqId, body)))
        return TransportEvent.SettingsView(verb, "dev-1", reqId, body, sig)
    }

    private fun loaded() {
        control.refresh(credential)
        control.handle(view(SettingsViewVerb.Catalog, link.lists.last(), catalogBody))
    }

    private fun sections() = control.state.computers["dev-1"]?.sections
    private fun item(id: String) = sections()!!.flatMap { s -> s.groups.flatMap { it.items } }.single { it.id == id }

    @Test
    fun aSignedCatalogForThisRequestIsShown() {
        loaded()
        assertEquals(listOf("alerts", "cap", "accounts", "share.create"), sections()!!.single().groups.single().items.map { it.id })
    }

    @Test
    fun unverifiedCatalogsAreNotShown() {
        control.refresh(credential)
        val reqId = link.lists.last()
        control.handle(view(SettingsViewVerb.Catalog, reqId, catalogBody, phoneId = "phone-2"))
        assertNull(sections())
        control.handle(view(SettingsViewVerb.Catalog, reqId, catalogBody, signer = phone))
        assertNull(sections())
        control.handle(TransportEvent.SettingsView(SettingsViewVerb.Catalog, "dev-1", reqId, catalogBody, null))
        assertNull(sections())
    }

    private fun standIn() = control.state.computers["dev-1"]?.standIn()

    @Test
    fun aComputerNotReadYetIsLoadingNotUnverified() {
        control.refresh(credential)
        assertEquals(SettingsStandIn.Loading, standIn())
        loaded()
        assertNull(standIn())
    }

    @Test
    fun anOfflineComputerIsOfflineNotUnverified() {
        control.refresh(credential)
        control.offline()
        assertEquals(SettingsStandIn.Offline, standIn())
        control.refresh(credential)
        control.handle(TransportEvent.RequestError(link.lists.last(), "desktop_offline"))
        assertEquals(SettingsStandIn.Offline, standIn())
    }

    @Test
    fun onlyACatalogThatFailsItsChecksIsUnverified() {
        control.refresh(credential)
        control.handle(view(SettingsViewVerb.Catalog, link.lists.last(), catalogBody, signer = phone))
        assertEquals(SettingsStandIn.Unverified, standIn())
        // Going offline afterwards does not hide it; reading again starts over.
        control.offline()
        assertEquals(SettingsStandIn.Unverified, standIn())
        control.refresh(credential)
        assertEquals(SettingsStandIn.Loading, standIn())
        control.handle(view(SettingsViewVerb.Catalog, link.lists.last(), "{}"))
        assertEquals(SettingsStandIn.Unverified, standIn())
    }

    @Test
    fun aStateTrueOrFalseIsShownAsOnOrOff() {
        assertEquals(true, stateBool(JsonPrimitive(true)))
        assertEquals(false, stateBool(JsonPrimitive(false)))
        assertNull(stateBool(JsonPrimitive("true")))
        assertNull(stateBool(JsonPrimitive("Running")))
        assertNull(stateBool(JsonPrimitive(3)))
        assertNull(stateBool(kotlinx.serialization.json.JsonNull))
    }

    @Test
    fun aCatalogNobodyAskedForIsDropped() {
        control.refresh(credential)
        control.handle(view(SettingsViewVerb.Catalog, "req-other", catalogBody))
        assertNull(sections())
    }

    @Test
    fun aCatalogIsTakenOncePerRequest() {
        loaded()
        val reqId = link.lists.last()
        control.handle(view(SettingsViewVerb.Catalog, reqId, catalogBody.replace("\"Alerts\"", "\"Other\"")))
        assertEquals("Alerts", item("alerts").label)
    }

    @Test
    fun changedNeedsAHigherRev() {
        loaded()
        control.handle(view(SettingsViewVerb.Changed, "", """{"rev":100,"items":[{"id":"alerts","value":false,"writable":true}]}"""))
        assertEquals(JsonPrimitive(true), item("alerts").value)
        control.handle(view(SettingsViewVerb.Changed, "", """{"rev":101,"items":[{"id":"alerts","value":false,"writable":false}]}"""))
        assertEquals(JsonPrimitive(false), item("alerts").value)
        assertFalse(item("alerts").writable)
        control.handle(view(SettingsViewVerb.Changed, "", """{"rev":101,"items":[{"id":"alerts","value":true,"writable":true}]}"""))
        assertEquals(JsonPrimitive(false), item("alerts").value)
    }

    @Test
    fun aTamperedChangedIsDropped() {
        loaded()
        val good = view(SettingsViewVerb.Changed, "", """{"rev":105,"items":[{"id":"alerts","value":false,"writable":true}]}""")
        control.handle(good.copy(body = good.body.replace("false", "true").replace("105", "106")))
        assertEquals(JsonPrimitive(true), item("alerts").value)
    }

    @Test
    fun setAppliedUpdatesTheRow() {
        loaded()
        control.set("dev-1", "alerts", "", "false", noteKey("alerts"), phone)
        val sent = link.sets.single()
        assertEquals("false", sent.valueJson)
        assertEquals(RowNote.Sending, control.state.computers["dev-1"]!!.notes[noteKey("alerts")])
        control.handle(TransportEvent.SettingsSetResult(sent.reqId, "applied", JsonPrimitive(false), null, null))
        assertEquals(JsonPrimitive(false), item("alerts").value)
        assertNull(control.state.computers["dev-1"]!!.notes[noteKey("alerts")])
    }

    @Test
    fun rowFieldsAndOrderAreSetByListId() {
        loaded()
        control.set("dev-1", "accounts.label", "r1", "\"Work\"", noteKey("accounts", "r1"), phone)
        control.handle(TransportEvent.SettingsSetResult(link.sets.last().reqId, "applied", null, null, null))
        assertEquals(JsonPrimitive("Work"), item("accounts").rows.first().values["label"])
        control.set("dev-1", "accounts", "", "[\"r2\",\"r1\"]", noteKey("accounts", "r2"), phone)
        control.handle(TransportEvent.SettingsSetResult(link.sets.last().reqId, "applied", null, null, null))
        assertEquals(listOf("r2", "r1"), item("accounts").rows.map { it.rowId })
    }

    @Test
    fun refusedShowsTheReasonUnderTheRow() {
        loaded()
        control.set("dev-1", "alerts", "", "false", noteKey("alerts"), phone)
        control.handle(TransportEvent.SettingsSetResult(link.sets.last().reqId, "refused", null, null, "no_window"))
        assertEquals(RowNote.Refused(ResultReason.NoWindow), control.state.computers["dev-1"]!!.notes[noteKey("alerts")])
        assertEquals(JsonPrimitive(true), item("alerts").value)
        control.set("dev-1", "alerts", "", "false", noteKey("alerts"), phone)
        control.handle(TransportEvent.RequestError(link.sets.last().reqId, "desktop_offline"))
        assertEquals(RowNote.Refused(ResultReason.DesktopOffline), control.state.computers["dev-1"]!!.notes[noteKey("alerts")])
    }

    @Test
    fun reasonsMapToWhatTheUserIsTold() {
        val expected = mapOf(
            "read_only" to ResultReason.ReadOnly,
            "unknown" to ResultReason.Unknown,
            "invalid_value" to ResultReason.InvalidValue,
            "blocked" to ResultReason.Blocked,
            "no_window" to ResultReason.NoWindow,
            "stale" to ResultReason.Stale,
            "replay" to ResultReason.Replay,
            "bad_signature" to ResultReason.BadSignature,
            "failed" to ResultReason.Failed,
            "desktop_offline" to ResultReason.DesktopOffline,
            "rate_limited" to ResultReason.RateLimited,
            "offline" to ResultReason.Offline,
            "changed" to ResultReason.Changed,
        )
        for ((code, reason) in expected) assertEquals(code, reason, resultReason(code))
        assertEquals(ResultReason.Failed, resultReason("bad_request"))
        assertEquals(ResultReason.Failed, resultReason("something new"))
        assertEquals(ResultReason.Failed, resultReason(null))
    }

    @Test
    fun withoutAKeyAChangeOrAnswerSaysSoUnderItAndSendsNothing() {
        loaded()
        val sends = link.sets.size + link.actions.size + link.answers.size
        control.keyUnavailable("dev-1", noteKey("alerts"))
        assertEquals(RowNote.Refused(ResultReason.E2eUnavailable), control.state.computers["dev-1"]!!.notes[noteKey("alerts")])
        control.keyUnavailable(card("c-1"))
        assertEquals(RowNote.Refused(ResultReason.E2eUnavailable), control.state.cardNotes["c-1"])
        assertEquals(sends, link.sets.size + link.actions.size + link.answers.size)
        // Worded with the existing "cannot send encrypted now" line, under the row like every other refusal.
        val ui = java.io.File("src/main/java/dev/navide/mobile/ui/ComputerSettings.kt").readText()
        assertTrue(ui.contains("ResultReason.E2eUnavailable -> R.string.pane_reason_e2e_unavailable"))
        // Each of the four settings paths says so instead of doing nothing.
        val vm = java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
        assertEquals(3, Regex("phoneKeys\\(\\) \\?: return@launch settingsControl.keyUnavailable\\(deviceId, noteKey\\)").findAll(vm).count())
        assertTrue(vm.contains("phoneKeys() ?: return@launch settingsControl.keyUnavailable(card)"))
        assertFalse(vm.contains("phoneKeys()?.let { settingsControl."))
    }

    private fun card(confirmId: String, expiresAt: Long = Long.MAX_VALUE) =
        ConfirmCard("dev-1", confirmId, "Cap", "Approve?", listOf(ConfirmItem("cap", "Cap: 4 → 8")), expiresAt)

    @Test
    fun needsConfirmWaitsForTheCardAndTheAnswerCarriesItsDigest() {
        loaded()
        control.set("dev-1", "cap", "", "8", noteKey("cap"), phone)
        control.handle(TransportEvent.SettingsSetResult(link.sets.last().reqId, "needs_confirm", null, "c1", null))
        control.handle(TransportEvent.Confirm(card("c1")))
        assertEquals(noteKey("cap"), control.state.cardOrigin["c1"])
        val shown = control.state.cards.single()
        control.answer(shown, ConfirmDecision.Approve, phone)
        val a = link.answers.single()
        assertEquals(confirmDigest("Cap", "Approve?", listOf(ConfirmItem("cap", "Cap: 4 → 8")), Long.MAX_VALUE), a.digest)
        assertEquals("approve", a.decision.wire)
        control.handle(TransportEvent.ConfirmAnswerResult(a.reqId, "c1", "approved", null, null))
        assertTrue(control.state.cards.isEmpty())
        assertEquals(JsonPrimitive(4), item("cap").value)
    }

    @Test
    fun clearedAndExpiredCardsAreRemoved() {
        loaded()
        control.set("dev-1", "cap", "", "8", noteKey("cap"), phone)
        control.handle(TransportEvent.SettingsSetResult(link.sets.last().reqId, "needs_confirm", null, "c1", null))
        control.handle(TransportEvent.Confirm(card("c1")))
        control.handle(TransportEvent.ConfirmCleared("dev-1", "c1", "rejected"))
        assertTrue(control.state.cards.isEmpty())
        assertEquals(RowNote.Refused(ResultReason.Declined), control.state.computers["dev-1"]!!.notes[noteKey("cap")])
        control.handle(TransportEvent.Confirm(card("c2", expiresAt = 1_000)))
        control.expire(999)
        assertEquals(1, control.state.cards.size)
        control.expire(1_000)
        assertTrue(control.state.cards.isEmpty())
    }

    @Test
    fun cardsFromAnUnpairedComputerAreIgnored() {
        loaded()
        control.handle(TransportEvent.Confirm(card("c1").copy(deviceId = "dev-9")))
        assertTrue(control.state.cards.isEmpty())
    }

    /** What the computer does: seal [url] to the phone's replyKey and sign it with its pairing key. */
    private fun seal(url: String, replyKey: String, ctx: ShareUrlContext, signer: PhoneKeys = computer): SealedShareUrl {
        val eph = X25519PrivateKeyParameters(ByteArray(32) { 3 }, 0)
        val epk = eph.generatePublicKey().encoded
        val reply = fromBase64Url(replyKey)
        val shared = ByteArray(32).also { X25519Agreement().apply { init(eph) }.calculateAgreement(X25519PublicKeyParameters(reply, 0), it, 0) }
        val info = shareUrlInfo(ctx)
        val nonce = ByteArray(12) { 5 }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(shareUrlKey(shared, epk, reply, info), "AES"), GCMParameterSpec(128, nonce))
        cipher.updateAAD(info)
        val unsigned = SealedShareUrl(toBase64Url(epk), toBase64Url(nonce), toBase64Url(cipher.doFinal(url.toByteArray())), "")
        return unsigned.copy(sig = signer.sign(sealedShareMessage(ctx, replyKey, unsigned)))
    }

    private fun startShare(): Pair<SettingsActionRequest, String> {
        loaded()
        control.createShare("dev-1", "share.create", "plan:a", noteKey("share.create"), phone)
        val req = link.actions.single()
        val args = Json.parseToJsonElement(req.argsJson).jsonObject
        assertEquals("plan:a", args["target"].str())
        val replyKey = args["replyKey"].str()!!
        assertEquals(32, fromBase64Url(replyKey).size)
        return req to replyKey
    }

    @Test
    fun aSealedLinkAfterTheCardIsOpenedAndShown() {
        val (req, replyKey) = startShare()
        control.handle(TransportEvent.SettingsActionResult(req.reqId, "needs_confirm", "c9", null, null, null))
        control.handle(TransportEvent.Confirm(card("c9")))
        val sealed = seal("https://share.navide.dev/s/abc#k=1", replyKey, ShareUrlContext(req.reqId, "phone-1", "dev-1"))
        control.handle(TransportEvent.ConfirmAnswerResult("req-answer", "c9", "approved", null, sealed))
        assertEquals("https://share.navide.dev/s/abc#k=1", control.state.computers["dev-1"]!!.shareLink)
    }

    @Test
    fun aSealedLinkWithAWrongSignatureIsDropped() {
        val (req, replyKey) = startShare()
        val sealed = seal("https://share.navide.dev/s/abc", replyKey, ShareUrlContext(req.reqId, "phone-1", "dev-1"), signer = phone)
        control.handle(TransportEvent.SettingsActionResult(req.reqId, "done", null, null, null, sealed))
        assertNull(control.state.computers["dev-1"]!!.shareLink)
    }

    @Test
    fun aLinkOffTheShareSiteIsDropped() {
        val (req, replyKey) = startShare()
        val sealed = seal("https://evil.example/s/abc", replyKey, ShareUrlContext(req.reqId, "phone-1", "dev-1"))
        control.handle(TransportEvent.SettingsActionResult(req.reqId, "done", null, null, null, sealed))
        assertNull(control.state.computers["dev-1"]!!.shareLink)
    }

    @Test
    fun anUnsealedLinkIsOnlyTakenFromTheDemo() {
        val (req, _) = startShare()
        control.handle(TransportEvent.SettingsActionResult(req.reqId, "done", null, null, null, null, demoUrl = "https://share.navide.dev/s/demo"))
        assertNull(control.state.computers["dev-1"]!!.shareLink)
    }

    @Test
    fun onlyShareSiteLinksPass() {
        assertTrue(isShareLink("https://share.navide.dev/s/abc#k=1"))
        assertFalse(isShareLink("http://share.navide.dev/s/abc"))
        assertFalse(isShareLink("https://share.navide.dev.evil.example/s/abc"))
        assertFalse(isShareLink("https://share.navide.dev:8443/s/abc"))
        assertFalse(isShareLink("https://user@share.navide.dev/s/abc"))
        assertFalse(isShareLink("https://share.navide.dev/x/abc"))
        assertFalse(isShareLink("javascript:alert(1)"))
        assertFalse(isShareLink("not a url"))
    }

    @Test
    fun helloCarriesTheLocale() {
        val f = parseFrame(helloFrame("phone-1", "token", "zh-Hant-TW"))!!
        assertEquals("mobile.hello", f["type"].str())
        assertEquals("zh-Hant-TW", f["locale"].str())
        assertEquals("zh-TW", helloLocale(Locale.forLanguageTag("zh-TW")))
        val long = Locale.forLanguageTag("en-US-x-aaaaaaaa-bbbbbbbb-cccccccc-dddddddd")
        assertTrue(helloLocale(long).length <= 35)
        assertEquals("en-US", helloLocale(long))
    }

    @Test
    fun settingsFramesAreRead() {
        val v = sessionEvent(parseFrame("""{"type":"mobile.settings.catalog","deviceId":"dev-1","reqId":"r","body":"{}","sig":"s"}""")!!)
        assertEquals(TransportEvent.SettingsView(SettingsViewVerb.Catalog, "dev-1", "r", "{}", "s"), v)
        assertNull(sessionEvent(parseFrame("""{"type":"mobile.settings.catalog","deviceId":"dev-1","reqId":"r","body":"{}"}""")!!))
        val card = sessionEvent(parseFrame("""{"type":"mobile.confirm","deviceId":"dev-1","confirmId":"c","title":"T","body":"B","items":[{"id":"i","label":"L"}],"expiresAt":5}""")!!)
        assertEquals(TransportEvent.Confirm(ConfirmCard("dev-1", "c", "T", "B", listOf(ConfirmItem("i", "L")), 5)), card)
        val result = sessionEvent(parseFrame("""{"type":"mobile.settings.action.result","reqId":"r","state":"done","sealed":{"epk":"e","nonce":"n","ct":"c","sig":"s"}}""")!!)
        assertNotNull((result as TransportEvent.SettingsActionResult).sealed)
    }

    private fun catalogFrom(deviceId: String, reqId: String, phoneId: String, signer: PhoneKeys): TransportEvent.SettingsView {
        val sig = signer.sign(settingsViewMessage(SettingsViewFields(SettingsViewVerb.Catalog, deviceId, phoneId, reqId, catalogBody)))
        return TransportEvent.SettingsView(SettingsViewVerb.Catalog, deviceId, reqId, catalogBody, sig)
    }

    @Test
    fun eachComputersViewIsCheckedWithThePhoneIdOfItsOwnCredential() {
        val laptop = PhoneKeys(ByteArray(32) { (it + 90).toByte() })
        val second = Credential("phone-2", "t" + n, listOf(PairedDesktop("dev-2", "Laptop", laptop.publicKey)))
        control.refresh(credential)
        val reqA = link.lists.last()
        control.refresh(second)
        val reqB = link.lists.last()
        control.handle(catalogFrom("dev-2", reqB, "phone-2", laptop))
        assertNotNull(control.state.computers["dev-2"]?.sections)
        // dev-1 belongs to phone-1: a view signed for phone-2 is not shown.
        control.handle(catalogFrom("dev-1", reqA, "phone-2", computer))
        assertNull(sections())
        assertTrue(control.state.computers["dev-1"]!!.unverified)
    }

    @Test
    fun oneCredentialEndingOrDroppingLeavesTheOtherComputersSettings() {
        val laptop = PhoneKeys(ByteArray(32) { (it + 90).toByte() })
        val second = Credential("phone-2", "t" + n, listOf(PairedDesktop("dev-2", "Laptop", laptop.publicKey)))
        loaded()
        control.refresh(second)
        control.handle(catalogFrom("dev-2", link.lists.last(), "phone-2", laptop))
        control.offline(setOf("dev-2"))
        assertNotNull(sections())
        control.forget(second)
        assertNull(control.state.computers["dev-2"])
        assertNotNull(sections())
    }
}
