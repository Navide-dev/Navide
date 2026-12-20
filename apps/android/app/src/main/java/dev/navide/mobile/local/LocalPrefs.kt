package dev.navide.mobile.local

import dev.navide.mobile.notifications.PaneEvent
import dev.navide.mobile.notifications.PaneEventKind
import kotlin.math.pow

// The phone's own settings ("This phone"): kept on this phone only, never sent to
// a computer (only the language reaches it, as the hello's locale).

/** Text size for the whole app; [scale] is the font scale used instead of the phone's. */
enum class TextSize(val scale: Float?) {
    System(null),
    Small(0.85f),
    Standard(1f),
    Large(1.15f),
    ExtraLarge(1.3f),
}

data class LocalPrefs(
    val notifyApprovals: Boolean = true,
    val notifyQuestions: Boolean = true,
    val notifyFinished: Boolean = true,
    val sound: Boolean = true,
    val vibration: Boolean = true,
    val textSize: TextSize = TextSize.System,
    val readAloud: Boolean = false,
    /** A TextToSpeech voice name; null follows the phone. */
    val voice: String? = null,
    /** 0..1, the speech-rate slider; 0.5 is the phone's normal rate. */
    val rate: Float = 0.5f,
) {
    fun notifies(kind: PaneEventKind): Boolean = when (kind) {
        PaneEventKind.Approval -> notifyApprovals
        PaneEventKind.Question -> notifyQuestions
        PaneEventKind.Done -> notifyFinished
    }

    /** The kinds that are on, in the order the settings list them. */
    fun notifiedKinds(): List<PaneEventKind> =
        listOf(PaneEventKind.Approval, PaneEventKind.Question, PaneEventKind.Done).filter(::notifies)

    /** As stored in the app's local preferences. */
    fun toMap(): Map<String, Any?> = mapOf(
        NOTIFY_APPROVALS to notifyApprovals,
        NOTIFY_QUESTIONS to notifyQuestions,
        NOTIFY_FINISHED to notifyFinished,
        SOUND to sound,
        VIBRATION to vibration,
        TEXT_SIZE to textSize.name,
        READ_ALOUD to readAloud,
        VOICE to voice,
        RATE to rate,
    )

    companion object {
        const val NOTIFY_APPROVALS = "notify.approval"
        const val NOTIFY_QUESTIONS = "notify.question"
        const val NOTIFY_FINISHED = "notify.done"
        const val SOUND = "sound"
        const val VIBRATION = "vibration"
        const val TEXT_SIZE = "textSize"
        const val READ_ALOUD = "readAloud"
        const val VOICE = "readAloud.voice"
        const val RATE = "readAloud.rate"

        /** Reads stored values; anything missing or of the wrong type takes its default. */
        fun fromMap(m: Map<String, *>): LocalPrefs {
            val d = LocalPrefs()
            fun bool(key: String, default: Boolean) = m[key] as? Boolean ?: default
            return LocalPrefs(
                notifyApprovals = bool(NOTIFY_APPROVALS, d.notifyApprovals),
                notifyQuestions = bool(NOTIFY_QUESTIONS, d.notifyQuestions),
                notifyFinished = bool(NOTIFY_FINISHED, d.notifyFinished),
                sound = bool(SOUND, d.sound),
                vibration = bool(VIBRATION, d.vibration),
                textSize = TextSize.entries.firstOrNull { it.name == m[TEXT_SIZE] } ?: d.textSize,
                readAloud = bool(READ_ALOUD, d.readAloud),
                voice = (m[VOICE] as? String)?.takeIf { it.isNotEmpty() },
                rate = ((m[RATE] as? Float) ?: d.rate).coerceIn(0f, 1f),
            )
        }
    }
}

/**
 * Which of a roster update's new events gets the banner, sound and vibration:
 * the first one of a kind the user keeps on. The Notifications list keeps them all.
 */
fun alertFor(fresh: List<PaneEvent>, prefs: LocalPrefs): PaneEvent? = fresh.firstOrNull { prefs.notifies(it.kind) }

/** The slider's 0..1 as a TextToSpeech speech rate: half speed to double, normal in the middle. */
fun speechRate(slider: Float): Float = 2f.pow(slider.coerceIn(0f, 1f) * 2f - 1f)

/** A TextToSpeech voice, reduced to what the voice list needs. */
data class VoiceInfo(val name: String, val language: String, val country: String, val needsNetwork: Boolean, val installed: Boolean)

/** A voice offered in the list: [number] is its "Voice n" label. */
data class VoiceChoice(val name: String, val number: Int, val needsNetwork: Boolean)

/**
 * The voices for the app's language, numbered in a stable order. Chinese voices
 * must match the region too (Taiwan and mainland voices differ in pronunciation).
 */
fun voiceChoices(voices: List<VoiceInfo>, language: String, country: String): List<VoiceChoice> =
    voices
        .filter { it.installed && it.language == language && (language != "zh" || it.country == country) }
        .sortedWith(compareBy<VoiceInfo> { it.needsNetwork }.thenBy { it.name })
        .mapIndexed { i, v -> VoiceChoice(v.name, i + 1, v.needsNetwork) }
