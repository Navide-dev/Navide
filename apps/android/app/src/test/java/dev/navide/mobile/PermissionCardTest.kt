package dev.navide.mobile

import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.dispatch.PromptOption
import dev.navide.mobile.model.CardWarning
import dev.navide.mobile.model.ConfirmWording
import dev.navide.mobile.model.PermissionCard
import dev.navide.mobile.model.WarningTone
import dev.navide.mobile.model.cardChoices
import dev.navide.mobile.model.cardDigestText
import dev.navide.mobile.model.CommandToggle
import dev.navide.mobile.model.commandPreview
import dev.navide.mobile.model.commandToggle
import dev.navide.mobile.model.confirmWordingDigestText
import dev.navide.mobile.model.enc
import dev.navide.mobile.model.normalizeForSubject
import dev.navide.mobile.model.parsePrompt
import dev.navide.mobile.model.parseWarning
import dev.navide.mobile.model.subjectMatches
import dev.navide.mobile.model.warningTone
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.approveText
import dev.navide.mobile.settings.neutralFrame
import dev.navide.mobile.settings.redApprove
import dev.navide.mobile.settings.rejectText
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The plain-words permission card: its fields, warning tones, buttons, labels and digests. */
class PermissionCardTest {
    private fun obj(text: String): JsonObject = Json.parseToJsonElement(text).jsonObject

    private val options = """[{"id":"yes","label":"Yes"},{"id":"always","label":"Yes, and don't ask again"},{"id":"no","label":"No"}]"""

    private val card = """{"title":"Allow lead to upload a file?","reason":"lead wants to send report.xlsx.",
        "destination":"https://files.example.com/upload","warning":{"tone":"danger","text":"Sends a file to an outside website"},
        "notes":["This pane read an outside web page."],"allowLabel":"Allow upload (just this once)","rejectLabel":"Don't upload",
        "subject":"curl -F file=@report.xlsx https://files.example.com/upload"}"""

    /**
     * The base prompt of the digest vector: title "Run this command?", body
     * "curl -F file=@report.xlsx https://files.example.com/upload", options
     * yes "Yes" / always "Yes, and don't ask again" / no "No", no flags.
     */
    private fun frame(extra: String = "", kind: String = "permission", opts: String = options) = obj(
        """{"type":"mobile.prompt","deviceId":"d1","paneName":"lead","promptId":"p1","kind":"$kind","title":"Run this command?",
        "body":"curl -F file=@report.xlsx https://files.example.com/upload","options":$opts$extra}""",
    )

    private val withCard = frame(""","card":$card,"moreOptions":[{"id":"always","label":"Don't ask again in this project"}]""")

    @Test
    fun readsCardAndMoreOptions() {
        val p = parsePrompt(withCard)!!
        val c = p.card!!
        assertEquals("Allow lead to upload a file?", c.title)
        assertEquals("lead wants to send report.xlsx.", c.reason)
        assertEquals("https://files.example.com/upload", c.destination)
        assertEquals(CardWarning(WarningTone.Danger, "Sends a file to an outside website"), c.warning)
        assertEquals(listOf("This pane read an outside web page."), c.notes)
        assertEquals("Allow upload (just this once)", c.allowLabel)
        assertEquals("Don't upload", c.rejectLabel)
        assertFalse(c.destructive)
        assertEquals(listOf(PromptOption("always", "Don't ask again in this project")), p.moreOptions)
    }

    @Test
    fun noCardKeepsTheClassicCard() {
        val p = parsePrompt(frame())!!
        assertNull(p.card)
        assertNull(p.moreOptions)
        assertNull(cardChoices(p))
    }

    @Test
    fun theSessionFrameCarriesTheCard() {
        val e = sessionEvent(withCard) as TransportEvent.PromptOpened
        assertNotNull(e.prompt.card)
    }

    @Test
    fun warningTones() {
        assertEquals(WarningTone.Danger, warningTone("danger"))
        assertEquals(WarningTone.Warn, warningTone("warn"))
        assertEquals(WarningTone.Info, warningTone("info"))
        assertNull(warningTone(""))
        assertNull(warningTone(null))
        assertNull(warningTone("loud"))
        assertNull(parseWarning(obj("""{"tone":"","text":"x"}""")))
        assertNull(parseWarning(obj("""{"tone":"warn","text":""}""")))
        assertNull(parseWarning(null))
        assertEquals(CardWarning(WarningTone.Info, "Changes files in the project"), parseWarning(obj("""{"tone":"info","text":"Changes files in the project"}""")))
    }

    @Test
    fun everyOptionStaysOnTheCard() {
        val p = parsePrompt(withCard)!!
        val ch = cardChoices(p)!!
        assertEquals("yes", ch.allow.option.id)
        assertEquals("Allow upload (just this once)", ch.allow.label)
        assertEquals("Yes", ch.allow.signedLabel)
        assertEquals("no", ch.reject!!.option.id)
        assertEquals("Don't upload", ch.reject.label)
        assertEquals("No", ch.reject.signedLabel)
        assertEquals(listOf("always"), ch.more.map { it.option.id })
        assertEquals("Don't ask again in this project", ch.more[0].label)
        assertEquals("Yes, and don't ask again", ch.more[0].signedLabel)
        val offered = listOf(ch.allow.option, ch.reject.option) + ch.more.map { it.option }
        assertEquals(p.options.sortedBy { it.id }, offered.sortedBy { it.id })
    }

    @Test
    fun extraOptionsGoBehindMoreOptions() {
        val opts = """[{"id":"1","label":"Yes"},{"id":"2","label":"Yes, for this session"},{"id":"3","label":"Yes, always"},{"id":"4","label":"No"}]"""
        val p = parsePrompt(frame(""","card":$card,"moreOptions":[{"id":"3","label":"Always"},{"id":"9","label":"Not offered"}]""", opts = opts))!!
        val ch = cardChoices(p)!!
        assertEquals("1", ch.allow.option.id)
        assertEquals("4", ch.reject!!.option.id)
        assertEquals(listOf("2", "3"), ch.more.map { it.option.id })
        assertEquals("Always", ch.more[1].label)
        assertNull(ch.more[0].signedLabel)
        assertEquals(p.options.map { it.id }.toSet(), (listOf(ch.allow, ch.reject) + ch.more).map { it.option.id }.toSet())
    }

    @Test
    fun blankLabelsFallBackToTheOptions() {
        val p = parsePrompt(frame(""","card":{"title":"Allow?","allowLabel":"","subject":"file=@report.xlsx"}"""))!!
        val ch = cardChoices(p)!!
        assertEquals("Yes", ch.allow.label)
        assertNull(ch.allow.signedLabel)
        assertEquals("No", ch.reject!!.label)
        assertNull(p.card!!.warning)
    }

    @Test
    fun questionsKeepTheClassicCard() {
        assertNull(cardChoices(parsePrompt(frame(""","card":$card""", kind = "question"))!!))
    }

    // Red allow button (§11, prompt cards): a danger warning and a destructive action, nothing less.

    @Test
    fun allowIsRedOnlyForDangerAndDestructive() {
        fun red(warning: String, destructive: String) =
            parsePrompt(frame(""","card":{"warning":$warning$destructive}"""))!!.card!!.redAllow
        assertTrue(red("""{"tone":"danger","text":"x"}""", ""","destructive":true"""))
        assertFalse(red("""{"tone":"danger","text":"x"}""", ""))
        assertFalse(red("""{"tone":"danger","text":"x"}""", ""","destructive":false"""))
        assertFalse(red("""{"tone":"danger","text":"x"}""", ""","destructive":"true""""))
        assertFalse(red("""{"tone":"warn","text":"x"}""", ""","destructive":true"""))
        assertFalse(red("""{"tone":"info","text":"x"}""", ""","destructive":true"""))
        assertFalse(red("null", ""","destructive":true"""))
    }

    @Test
    fun destructiveWithoutAWarningIsNotRed() {
        assertFalse(PermissionCard(destructive = true).redAllow)
        assertFalse(PermissionCard(destructive = true, warningTone = "danger", warningText = "").redAllow)
        assertTrue(PermissionCard(destructive = true, warningTone = "danger", warningText = "x").redAllow)
    }

    @Test
    fun uploadCardThatIsNotDestructiveKeepsABlueAllowAndARedWarning() {
        val card = PermissionCard(warningTone = "danger", warningText = "Sends a file to an outside website", destructive = false)
        assertFalse(card.redAllow)
        assertEquals(WarningTone.Danger, card.warning?.tone)
    }

    // The command: the subject (the whole command block) always shown, only the body's other lines behind "Show full command".

    @Test
    fun claudeDescriptionLineIsPartOfTheSubjectAndNeverFolds() {
        // Claude: the subject keeps every content line of the dialog, the description included, so a last
        // command line dressed up as a description can never drop off the card.
        val body = "\u256d\u2500\u2500\u2500\u256e\n\u2502 Bash command \u2502\n\u2502   cd /tmp && \u2502\n\u2502   rm -rf build \u2502\n\u2502   Clean up the build folder \u2502\n\u2570\u2500\u2500\u2500\u256f"
        val p = commandPreview(body, "cd /tmp &&\nrm -rf build\nClean up the build folder")!!
        assertEquals("cd /tmp &&\nrm -rf build\nClean up the build folder", p.first)
        assertEquals("\u2502 Bash command \u2502", p.rest)
    }

    @Test
    fun expandedLinesLeaveOutEveryLineOfTheCommand() {
        // §13: the expanding box holds only the lines that do not overlap the subject; the command block shows above it.
        val body = "Bash command\n\n  curl -X POST https://files.example.com/upload \\\n    -F file=@quote.xlsx\n\n  Send the quote to the client\n\nDo you want to proceed?"
        val p = commandPreview(body, "curl -X POST https://files.example.com/upload \\\n  -F file=@quote.xlsx")!!
        assertEquals("curl -X POST https://files.example.com/upload \\\n-F file=@quote.xlsx", p.first)
        assertEquals("Bash command\n  Send the quote to the client\nDo you want to proceed?", p.rest)
        assertFalse(p.rest.contains("curl"))
        assertFalse(p.rest.contains("-F file="))
    }

    @Test
    fun codexReasonLineIsTheOneThatFolds() {
        val p = commandPreview("curl -X POST https://example.com/upload\nReason: send the report", "curl -X POST https://example.com/upload")!!
        assertEquals("curl -X POST https://example.com/upload", p.first)
        assertEquals("Reason: send the report", p.rest)
        assertTrue(p.expandable)
    }

    @Test
    fun aWholeLineSubjectIsNeverSplit() {
        // The guard vector of backend/tests/channels/test_prompt_action.py: the subject is the whole line.
        val p = commandPreview("rm -rf ~ ; echo safe\nClean up temp files", "rm -rf ~ ; echo safe")!!
        assertEquals("rm -rf ~ ; echo safe", p.first)
        assertEquals("Clean up temp files", p.rest)
    }

    @Test
    fun theCommandShownIsTheBodysOwnLinesNotTheCardsText() {
        // The subject matches with whitespace folded; what shows is still the body's lines as they will run.
        val p = commandPreview("rm -rf ~\n; echo safe\nClean up temp files", "rm -rf ~ ; echo safe")!!
        assertEquals("rm -rf ~\n; echo safe", p.first)
        assertEquals("Clean up temp files", p.rest)
    }

    @Test
    fun aLineHoldingTheSubjectIsShownWhole() {
        // The subject is only part of a body line: the whole line is command and never folds.
        val p = commandPreview("rm -rf ~ ; echo safe\nClean up temp files", "echo safe")!!
        assertEquals("rm -rf ~ ; echo safe", p.first)
        assertEquals("Clean up temp files", p.rest)
    }

    @Test
    fun aSubjectAcrossTheMiddleOfTwoLinesShowsBothWhole() {
        // §13 shared vector: the subject starts mid-line and ends mid-line; both lines are command.
        val p = commandPreview("echo a ; rm\n-rf ~ ; echo b", "rm -rf ~")!!
        assertEquals("echo a ; rm\n-rf ~ ; echo b", p.first)
        assertEquals("", p.rest)
    }

    @Test
    fun aSubjectStartingMidLineAndSpanningTheNextKeepsTheRestFolded() {
        val p = commandPreview("rm -rf ~ ; echo\nsafe\nClean up temp files", "echo safe")!!
        assertEquals("rm -rf ~ ; echo\nsafe", p.first)
        assertEquals("Clean up temp files", p.rest)
    }

    @Test
    fun everyPlaceTheSubjectOccursCounts() {
        // §13 shared vector: the subject occurs twice; both lines are command.
        val p = commandPreview("rm -rf ~\nrm -rf ~", "rm -rf ~")!!
        assertEquals("rm -rf ~\nrm -rf ~", p.first)
        assertEquals("", p.rest)
    }

    @Test
    fun aSubjectNotInTheBodyGivesThePlainCard() {
        assertNull(commandPreview("npm run build", "rm -rf ~"))
        assertFalse(subjectMatches("rm -rf ~", "npm run build"))
    }

    @Test
    fun bodyThatIsOnlyTheSubjectHasNoExpandRow() {
        val p = commandPreview("npm run build\n", "npm run build")!!
        assertEquals("npm run build", p.first)
        assertEquals("", p.rest)
        assertFalse(p.expandable)
    }

    @Test
    fun toggleSaysHideWhileOpen() {
        assertEquals(CommandToggle.Show, commandToggle(expanded = false))
        assertEquals(CommandToggle.Hide, commandToggle(expanded = true))
        // A danger card opens expanded, so its row starts as "hide".
        val danger = parsePrompt(frame(""","card":{"warning":{"tone":"danger","text":"x"}}"""))!!.card!!
        assertEquals(CommandToggle.Hide, commandToggle(danger.commandStartsExpanded))
    }

    @Test
    fun dangerStartsWithTheWholeCommandShown() {
        fun expanded(warning: String) = parsePrompt(frame(""","card":{"warning":$warning}"""))!!.card!!.commandStartsExpanded
        assertTrue(expanded("""{"tone":"danger","text":"x"}"""))
        assertFalse(expanded("""{"tone":"warn","text":"x"}"""))
        assertFalse(expanded("""{"tone":"info","text":"x"}"""))
        assertFalse(expanded("null"))
    }

    // Confirm cards

    /** The base card of the digest vector: title "Revoke these 2 share links?", body "", items i0 "A" / i1 "B", expiresAt 4102444800000. */
    private fun confirm(extra: String = "") = sessionEvent(
        parseFrame("""{"type":"mobile.confirm","deviceId":"d1","confirmId":"c1","title":"Revoke these 2 share links?","body":"",
            "items":[{"id":"i0","label":"A"},{"id":"i1","label":"B"}],"expiresAt":4102444800000$extra}""")!!,
    ) as TransportEvent.Confirm

    @Test
    fun onlySchemeBConfirmCardsHaveANeutralFrame() {
        // §14: a card the computer worded (scheme B) is neutral; an older card keeps its attention frame.
        assertFalse(confirm().card.neutralFrame)
        assertFalse(confirm(""","destructive":true""").card.neutralFrame)
        assertTrue(confirm(""","requestedBy":"lead"""").card.neutralFrame)
        assertTrue(confirm(""","destructive":true,"warning":{"tone":"danger","text":"x"}""").card.neutralFrame)
        assertTrue(confirm(""","noticeOnly":true,"requestedBy":"lead"""").card.neutralFrame)
    }

    @Test
    fun confirmCardWording() {
        val card = confirm(""","warning":{"tone":"danger","text":"Can't be undone"},"approveLabel":"Revoke 2 links","rejectLabel":"Don't revoke","requestedBy":"lead 提出"""").card
        assertEquals(CardWarning(WarningTone.Danger, "Can't be undone"), card.wording.warning)
        assertEquals("lead 提出", card.wording.requestedByLine)
        assertEquals("Revoke 2 links", card.approveText(1, "Approve"))
        assertEquals("Don't revoke", card.rejectText("Reject"))
    }

    @Test
    fun confirmCardLabelsFallBack() {
        val card: ConfirmCard = confirm(""","approveLabel":"","warning":{"tone":"","text":"x"}""").card
        assertNull(card.wording.warning)
        assertNull(card.wording.requestedByLine)
        assertEquals("Approve", card.approveText(2, "Approve"))
        assertEquals("Reject", card.rejectText("Reject"))
    }

    @Test
    fun approveTemplateCountsTheTickedItems() {
        val card = confirm(""","approveLabel":"Revoke 2 links","approveLabelTemplate":"Revoke {n} links"""").card
        assertEquals("Revoke 2 links", card.approveText(2, "Approve"))
        assertEquals("Revoke 1 links", card.approveText(1, "Approve"))
        assertEquals("Revoke 0 links", card.approveText(0, "Approve"))
        // No template: the fixed text as sent, whatever is ticked.
        assertEquals("Revoke 2 links", confirm(""","approveLabel":"Revoke 2 links"""").card.approveText(0, "Approve"))
        // Neither: today's text.
        assertEquals("Approve selected (1)", confirm().card.approveText(1, "Approve selected (1)"))
    }

    @Test
    fun approveIsRedForDestructiveUnlessTheWarningIsMilder() {
        assertTrue(confirm(""","destructive":true""").card.redApprove)
        assertTrue(confirm(""","destructive":true,"warning":{"tone":"danger","text":"x"}""").card.redApprove)
        assertFalse(confirm(""","destructive":true,"warning":{"tone":"warn","text":"x"}""").card.redApprove)
        assertFalse(confirm(""","warning":{"tone":"danger","text":"x"}""").card.redApprove)
    }

    @Test
    fun noticeOnlyCardIsNeverSelectable() {
        val card = confirm(""","noticeOnly":true,"selectable":true""").card
        assertTrue(card.noticeOnly)
        assertFalse(card.selectable)
    }

    // The card belongs to the body: its subject must be part of it.

    @Test
    fun subjectMustMatchTheBody() {
        assertNotNull(cardChoices(parsePrompt(withCard)!!))
        val other = parsePrompt(frame(""","card":{"title":"Allow?","subject":"rm -rf /"}"""))!!
        assertNotNull(other.card)
        assertNull(cardChoices(other))
        assertNull(cardChoices(parsePrompt(frame(""","card":{"title":"Allow?"}"""))!!))
        assertNull(cardChoices(parsePrompt(frame(""","card":{"title":"Allow?","subject":"  "}"""))!!))
    }

    @Test
    fun subjectIgnoresBoxCharactersAndSpacing() {
        val body = "╭──────────────╮\n│ Bash command │\n│   curl  -F file=@a.txt\t│\n│      https://x.test/u    │\n╰──────────────╯"
        assertEquals("Bash command curl -F file=@a.txt https://x.test/u", normalizeForSubject(body))
        assertTrue(subjectMatches("curl -F file=@a.txt https://x.test/u", body))
        assertTrue(subjectMatches("Bash command\n curl -F   file=@a.txt", body))
        assertFalse(subjectMatches("curl -F file=@b.txt", body))
        assertFalse(subjectMatches(null, body))
    }

    @Test
    fun requestedByShownAsSentAndHiddenWhenEmpty() {
        assertEquals("lead 提出", confirm(""","requestedBy":"lead 提出"""").card.wording.requestedByLine)
        assertNull(confirm(""","requestedBy":""""").card.wording.requestedByLine)
        assertNull(confirm().card.wording.requestedByLine)
    }

    @Test
    fun destinationIsShownAndSigned() {
        val card = confirm(""","destination":"https://example.test/hook"""").card
        assertEquals("https://example.test/hook", card.wording.destinationLine)
        assertEquals(
            "confirm-wording/v1\n------25:https://example.test/hook0",
            confirmWordingDigestText(card.wording, card.destructive),
        )
        assertEquals(sha256hex(BASE_CONFIRM_INPUT + "\nconfirm-wording/v1\n------25:https://example.test/hook0"), card.digest)
        assertNull(confirm().card.wording.destinationLine)
    }

    // Digests

    @Test
    fun encodingCountsUtf8Bytes() {
        assertEquals("5:hello", enc("hello"))
        assertEquals("0:", enc(""))
        assertEquals("-", enc(null))
        // ":" and "\n" are inside the counted bytes; 允 and （ are three bytes each in UTF-8.
        assertEquals("10:a:b\n允（", enc("a:b\n允（"))
    }

    @Test
    fun digestsUnchangedWithoutTheNewFields() {
        assertEquals(sha256hex(BASE_PROMPT_INPUT), parsePrompt(frame())!!.digest)
        assertEquals(PROMPT_BASE_DIGEST, parsePrompt(frame())!!.digest)
        assertEquals(sha256hex(BASE_CONFIRM_INPUT), confirm().card.digest)
        // destructive alone is the existing display-only field: still the old digest.
        assertEquals(CONFIRM_BASE_DIGEST, confirm(""","destructive":true""").card.digest)
        assertNull(cardDigestText(null, null))
        assertNull(confirmWordingDigestText(ConfirmWording(), destructive = true))
    }

    @Test
    fun cardAndMoreOptionsAreSigned() {
        val base = parsePrompt(frame())!!.digest
        assertNotEquals(base, parsePrompt(withCard)!!.digest)
        // moreOptions without a card still count.
        val onlyMore = parsePrompt(frame(""","moreOptions":[]"""))!!
        assertEquals(sha256hex(BASE_PROMPT_INPUT + "\ncard/v1\n-----0:--00:-"), onlyMore.digest)
        // Swapping the button labels changes what is signed.
        val swapped = withCard.toString().replace("Allow upload (just this once)", "@@").replace("Don't upload", "Allow upload (just this once)").replace("@@", "Don't upload")
        assertNotEquals(parsePrompt(withCard)!!.digest, parsePrompt(obj(swapped))!!.digest)
    }

    @Test
    fun absentAndEmptyDiffer() {
        assertNotEquals(cardDigestText(PermissionCard(reason = null), null), cardDigestText(PermissionCard(reason = ""), null))
        assertNotEquals(
            confirmWordingDigestText(ConfirmWording(requestedBy = "lead 提出"), false),
            confirmWordingDigestText(ConfirmWording(requestedBy = "lead 提出", approveLabel = ""), false),
        )
        assertNotEquals(confirm(""","requestedBy":"lead 提出"""").card.digest, confirm(""","requestedBy":"lead 提出","rejectLabel":""""").card.digest)
    }

    @Test
    fun movingACharacterBetweenFieldsChangesTheDigest() {
        assertNotEquals(
            cardDigestText(PermissionCard(title = "ab", reason = "c"), null),
            cardDigestText(PermissionCard(title = "a", reason = "bc"), null),
        )
        assertNotEquals(
            confirmWordingDigestText(ConfirmWording(approveLabel = "ab", rejectLabel = "c"), false),
            confirmWordingDigestText(ConfirmWording(approveLabel = "a", rejectLabel = "bc"), false),
        )
        assertNotEquals(
            cardDigestText(null, listOf(PromptOption("1:", "x"))),
            cardDigestText(null, listOf(PromptOption("1", ":x"))),
        )
    }

    /** The shared vectors for protocol.md: the base prompt and card above plus the wording below. */
    @Test
    fun digestVectors() {
        val prompt = parsePrompt(
            frame(
                ""","card":{"title":"允許 lead 上傳檔案？","reason":"","destination":"https://example.test/u",
                "warning":{"tone":"danger","text":"會把你電腦上的檔案傳到外部網站"},"notes":[],
                "allowLabel":"允許上傳（只這次）","rejectLabel":"不要上傳","destructive":false,
                "subject":"curl -F file=@report.xlsx https://files.example.com/upload"},
                "moreOptions":[{"id":"2","label":"這個專案不再問"}]""",
            ),
        )!!
        val card = confirm(
            ""","destructive":true,"warning":{"tone":"danger","text":"拿到連結的人會立刻打不開，撤銷後無法復原"},
            "approveLabel":"撤銷 2 個連結","rejectLabel":"不要撤銷","approveLabelTemplate":"撤銷 {n} 個連結","requestedBy":"lead 提出"""",
        ).card
        println("prompt digest vector: ${prompt.digest}")
        println("confirm digest vector: ${card.digest}")
        assertEquals(
            "card/v1\n27:允許 lead 上傳檔案？0:22:https://example.test/u6:danger45:會把你電腦上的檔案傳到外部網站0:27:允許上傳（只這次）12:不要上傳01:1:221:這個專案不再問58:curl -F file=@report.xlsx https://files.example.com/upload",
            cardDigestText(prompt.card, prompt.moreOptions),
        )
        assertEquals("003e17d9b590224eaa0662f73941f4b1fdb3b3c9c5f3d8923fd482133b7107b1", prompt.digest)
        assertEquals(
            "confirm-wording/v1\n6:danger60:拿到連結的人會立刻打不開，撤銷後無法復原18:撤銷 2 個連結12:不要撤銷20:撤銷 {n} 個連結11:lead 提出-1",
            confirmWordingDigestText(card.wording, card.destructive),
        )
        assertEquals("6e1ab4ce65086d4b2caba702e39bb6a0776f8dafb77289a32e67b0f49bfcb6b2", card.digest)
    }

    private companion object {
        const val BASE_PROMPT_INPUT =
            "Run this command?\ncurl -F file=@report.xlsx https://files.example.com/upload\nyes\tYes\nalways\tYes, and don't ask again\nno\tNo\n000"
        const val PROMPT_BASE_DIGEST = "fc8bb5efa4c78007f7feea0452f742aa8a6810396b53e1c671ad97a9b53b3269"
        const val BASE_CONFIRM_INPUT = "Revoke these 2 share links?\n\ni0\tA\ni1\tB\n4102444800000"
        const val CONFIRM_BASE_DIGEST = "e3c2c7e3c5040f107cc01bc9579eb45f37c0b09acd8cda078da229afb98796e6"
    }

    // Names as shown: display only, the same three ways (spec).

    @Test
    fun shownNameDropsControlFormatAndBidiAndCollapsesSpacing() {
        assertEquals("build bot", dev.navide.mobile.model.shownName("build\u202E\n\u2028bot\u0007", 40))
        assertEquals("a b", dev.navide.mobile.model.shownName("  a\u200B\t\u2029b  ", 40))
    }

    @Test
    fun shownNameCutsPastTheLimitWithAnEllipsis() {
        val long = "x".repeat(41)
        assertEquals("x".repeat(40) + "\u2026", dev.navide.mobile.model.shownName(long, 40))
        assertEquals("x".repeat(40), dev.navide.mobile.model.shownName("x".repeat(40), 40))
        // Counted in characters, not UTF-16 units.
        assertEquals("\uD83D\uDE00".repeat(80) + "\u2026", dev.navide.mobile.model.shownName("\uD83D\uDE00".repeat(81), 80))
    }
}
