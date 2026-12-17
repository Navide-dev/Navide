package dev.navide.mobile

import java.io.File
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The app's text follows the desktop app's translations (src/renderer/src/i18n/locales),
 * like the iOS LocalizationToneTests: French punctuation and quotes take a no-break space,
 * German says Sie, Japanese says コンピューター, Korean ends in 해요체 and keeps agent and
 * pane in English.
 */
class LocalizationToneTest {
    private val res = listOf(File("src/main/res"), File("app/src/main/res")).first { it.isDirectory }

    private fun strings(dir: String): Map<String, String> =
        Regex("<string name=\"([^\"]+)\">(.*?)</string>").findAll(File(res, "$dir/strings.xml").readText()).associate { it.groupValues[1] to it.groupValues[2] }

    private fun check(dir: String, pattern: String, why: String) {
        val re = Regex(pattern)
        val bad = strings(dir).filterValues { re.containsMatchIn(it) }.map { (k, v) -> "$k: $v" }
        assertTrue("$dir: $why: $bad", bad.isEmpty())
    }

    @Test
    fun frenchUsesANoBreakSpace() =
        check("values-fr", " [?!:;»]|« ", "a no-break space (U+00A0) before ? ! : ; » and after «")

    @Test
    fun germanSaysSie() =
        check(
            "values-de",
            "(?<!\\p{L})([Dd]u|[Dd]ich|[Dd]ir|[Dd]ein(e|er|es|em|en)?)(?!\\p{L})" +
                "|(?<!\\p{L})(Versuche|Verwende|Melde|Tippe|Wähle|Öffne|Gib|Prüfe|Hake) (es|dich|dasselbe|mindestens|\\p{L}+e(?!\\p{L}))",
            "Sie, not du",
        )

    @Test
    fun japaneseSaysComputer() = check("values-ja", "パソコン", "コンピューター, as on the desktop")

    @Test
    fun koreanEndsInHaeyo() = check("values-ko", "(니다|니까)(?=[.?!]|\\s|$)", "해요체, as on the desktop")

    @Test
    fun koreanKeepsAgentAndPaneInEnglish() =
        check("values-ko", "에이전트|패널|패인", "agent and pane in English, as on the desktop")
}
