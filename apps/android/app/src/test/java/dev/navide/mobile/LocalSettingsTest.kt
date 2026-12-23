package dev.navide.mobile

import dev.navide.mobile.local.APP_LANGUAGES
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.local.TextSize
import dev.navide.mobile.local.VoiceInfo
import dev.navide.mobile.local.alertFor
import dev.navide.mobile.local.appLanguageFor
import dev.navide.mobile.local.speechRate
import dev.navide.mobile.local.voiceChoices
import dev.navide.mobile.notifications.PaneEvent
import dev.navide.mobile.notifications.PaneEventKind
import java.io.File
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LocalSettingsTest {
    /** Unit tests run in the app module's folder. */
    private val res = File(System.getProperty("user.dir"), "src/main/res")

    private fun event(kind: PaneEventKind, pane: String = "p") = PaneEvent("$pane-$kind", "d\u0000w\u0000$pane", kind, "Mac", pane, "w", 1L)

    @Test
    fun defaultsMatchTheMockups() {
        val p = LocalPrefs()
        assertEquals(listOf(PaneEventKind.Approval, PaneEventKind.Question, PaneEventKind.Done), p.notifiedKinds())
        assertTrue(p.sound && p.vibration)
        assertEquals(TextSize.System, p.textSize)
        assertEquals(false, p.readAloud)
        assertNull(p.voice)
        assertEquals(0.5f, p.rate)
    }

    @Test
    fun storedValuesRoundTrip() {
        val p = LocalPrefs(
            notifyApprovals = false, notifyQuestions = true, notifyFinished = false, sound = false, vibration = true,
            textSize = TextSize.ExtraLarge, readAloud = true, voice = "cmn-tw-x-ctc-local", rate = 0.8f,
        )
        assertEquals(p, LocalPrefs.fromMap(p.toMap()))
        assertEquals(LocalPrefs(), LocalPrefs.fromMap(LocalPrefs().toMap()))
    }

    @Test
    fun missingOrWrongValuesFallBack() {
        assertEquals(LocalPrefs(), LocalPrefs.fromMap(emptyMap<String, Any>()))
        val odd = LocalPrefs.fromMap(
            mapOf(LocalPrefs.SOUND to "no", LocalPrefs.TEXT_SIZE to "Huge", LocalPrefs.RATE to 7f, LocalPrefs.VOICE to "", "appearance" to "Dark"),
        )
        assertEquals(true, odd.sound)
        assertEquals(TextSize.System, odd.textSize)
        assertEquals(1f, odd.rate)
        assertNull(odd.voice)
    }

    @Test
    fun onlyKindsKeptOnGetTheBanner() {
        val fresh = listOf(event(PaneEventKind.Done, "a"), event(PaneEventKind.Approval, "b"), event(PaneEventKind.Question, "c"))
        assertEquals("a", alertFor(fresh, LocalPrefs())?.paneName)
        assertEquals("b", alertFor(fresh, LocalPrefs(notifyFinished = false))?.paneName)
        assertEquals("c", alertFor(fresh, LocalPrefs(notifyFinished = false, notifyApprovals = false))?.paneName)
        assertNull(alertFor(fresh, LocalPrefs(notifyFinished = false, notifyApprovals = false, notifyQuestions = false)))
        assertNull(alertFor(emptyList(), LocalPrefs()))
    }

    @Test
    fun summaryListsTheKindsThatAreOn() {
        assertEquals(listOf(PaneEventKind.Approval, PaneEventKind.Done), LocalPrefs(notifyQuestions = false).notifiedKinds())
        assertEquals(emptyList<PaneEventKind>(), LocalPrefs(notifyApprovals = false, notifyQuestions = false, notifyFinished = false).notifiedKinds())
    }

    @Test
    fun textSizesAreThePhonesFontScaleSteps() {
        assertEquals(listOf(TextSize.System, TextSize.Small, TextSize.Standard, TextSize.Large, TextSize.ExtraLarge), TextSize.entries)
        assertNull(TextSize.System.scale)
        assertEquals(listOf(0.85f, 1f, 1.15f, 1.3f), TextSize.entries.mapNotNull { it.scale })
    }

    @Test
    fun speechRateIsNormalInTheMiddle() {
        assertEquals(0.5f, speechRate(0f), 1e-6f)
        assertEquals(1f, speechRate(0.5f), 1e-6f)
        assertEquals(2f, speechRate(1f), 1e-6f)
        assertEquals(2f, speechRate(3f), 1e-6f)
    }

    @Test
    fun voicesAreTheAppLanguagesNumberedOnDeviceFirst() {
        val voices = listOf(
            VoiceInfo("cmn-tw-x-ctd-network", "zh", "TW", needsNetwork = true, installed = true),
            VoiceInfo("cmn-tw-x-ctc-local", "zh", "TW", needsNetwork = false, installed = true),
            VoiceInfo("cmn-cn-x-ccc-local", "zh", "CN", needsNetwork = false, installed = true),
            VoiceInfo("cmn-tw-x-cte-local", "zh", "TW", needsNetwork = false, installed = false),
            VoiceInfo("en-us-x-sfg-local", "en", "US", needsNetwork = false, installed = true),
            VoiceInfo("cmn-tw-x-ctb-local", "zh", "TW", needsNetwork = false, installed = true),
        )
        val zh = voiceChoices(voices, "zh", "TW")
        assertEquals(listOf("cmn-tw-x-ctb-local", "cmn-tw-x-ctc-local", "cmn-tw-x-ctd-network"), zh.map { it.name })
        assertEquals(listOf(1, 2, 3), zh.map { it.number })
        assertEquals(listOf(false, false, true), zh.map { it.needsNetwork })
        // Other languages match on the language alone.
        assertEquals(listOf("en-us-x-sfg-local"), voiceChoices(voices, "en", "GB").map { it.name })
        assertEquals(emptyList<String>(), voiceChoices(voices, "ja", "JP").map { it.name })
    }

    @Test
    fun languagesAreTheDesktopsElevenWithTranslations() {
        assertEquals(
            listOf("en", "zh-TW", "zh-CN", "ja", "ko", "de", "fr", "es", "pt-BR", "ru", "vi"),
            APP_LANGUAGES.map { it.tag },
        )
        // Each has a strings folder, and there is none without a language.
        val folders = APP_LANGUAGES.map { l ->
            if (l.tag == "en") "values" else "values-" + l.tag.replace("-", "-r")
        }.toSet()
        val present = res.list()!!.filter { File(res, "$it/strings.xml").isFile }.toSet()
        assertEquals(present, folders)
        // The phone's own language page offers the same set.
        val config = File(res, "xml/locales_config.xml").readText()
        val tags = Regex("android:name=\"([^\"]+)\"").findAll(config).map { it.groupValues[1] }.toList()
        assertEquals(APP_LANGUAGES, tags.map { appLanguageFor(Locale.forLanguageTag(it)) })
    }

    @Test
    fun localesMapToTheirAppLanguage() {
        assertEquals("zh-TW", appLanguageFor(Locale.forLanguageTag("zh-Hant-HK"))?.tag)
        assertEquals("zh-TW", appLanguageFor(Locale.forLanguageTag("zh-TW"))?.tag)
        assertEquals("zh-CN", appLanguageFor(Locale.forLanguageTag("zh-Hans"))?.tag)
        assertEquals("zh-CN", appLanguageFor(Locale.forLanguageTag("zh-CN"))?.tag)
        assertEquals("pt-BR", appLanguageFor(Locale.forLanguageTag("pt-PT"))?.tag)
        assertEquals("en", appLanguageFor(Locale.forLanguageTag("en-GB"))?.tag)
        assertNull(appLanguageFor(Locale.forLanguageTag("it-IT")))
    }

    @Test
    fun everyLanguageHasThePhoneSettingsStrings() {
        val keys = listOf(
            "settings_local_list_separator", "settings_local_text_size_system", "settings_local_text_size_small",
            "settings_local_text_size_standard", "settings_local_text_size_large", "settings_local_text_size_extra_large",
            "settings_local_read_replies_aloud_voice", "settings_local_read_replies_aloud_voice_n",
            "settings_local_read_replies_aloud_voice_network", "settings_local_read_replies_aloud_rate",
            "settings_local_read_replies_aloud_preview", "settings_local_read_replies_aloud_sample",
        )
        for (dir in res.list()!!.filter { File(res, "$it/strings.xml").isFile }) {
            val xml = File(res, "$dir/strings.xml").readText()
            for (k in keys) assertTrue("$dir lacks $k", xml.contains("<string name=\"$k\">"))
        }
    }
}
