package dev.navide.mobile.local

import android.app.LocaleManager
import android.content.Context
import android.content.res.Configuration
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import android.os.LocaleList
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.speech.tts.TextToSpeech
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.Locale

const val LOCAL_PREFS = "navide.local"
private const val LANGUAGE = "language"

/** The phone's own language page for this app exists from Android 13. */
val hasSystemLanguagePage: Boolean get() = Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU

/** The language picked in the app (Android 12 and earlier); null follows the phone. */
fun pickedLanguage(context: Context): String? =
    context.getSharedPreferences(LOCAL_PREFS, Context.MODE_PRIVATE).getString(LANGUAGE, null)

fun pickLanguage(context: Context, tag: String?) {
    context.getSharedPreferences(LOCAL_PREFS, Context.MODE_PRIVATE).edit().apply {
        if (tag == null) remove(LANGUAGE) else putString(LANGUAGE, tag)
    }.commit()
}

/** Android 12 and earlier: the activity's context in the language picked in the app. */
fun Context.inPickedLanguage(): Context {
    if (hasSystemLanguagePage) return this
    val tag = pickedLanguage(this) ?: return this
    val config = Configuration(resources.configuration)
    config.setLocales(LocaleList(Locale.forLanguageTag(tag)))
    return createConfigurationContext(config)
}

/** The app's own language, or null when it follows the phone. */
fun currentAppLanguage(context: Context): AppLanguage? {
    if (hasSystemLanguagePage) {
        val locales = context.getSystemService(LocaleManager::class.java).applicationLocales
        return if (locales.isEmpty) null else appLanguageFor(locales[0])
    }
    return pickedLanguage(context)?.let { appLanguageFor(Locale.forLanguageTag(it)) }
}

/** The sound and vibration of a new notification while the app is open. */
fun playAlert(context: Context, prefs: LocalPrefs) {
    if (prefs.sound) {
        RingtoneManager.getRingtone(context, RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION))?.apply {
            audioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION).build()
            play()
        }
    }
    if (prefs.vibration) {
        val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            context.getSystemService(VibratorManager::class.java).defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Vibrator::class.java)
        }
        vibrator?.vibrate(VibrationEffect.createOneShot(200, VibrationEffect.DEFAULT_AMPLITUDE))
    }
}

/** Reads the panes' replies aloud with the phone's voices; started on first use. */
class ReplyReader(private val context: Context) {
    private var tts: TextToSpeech? = null
    private var ready = false
    private var pending: (() -> Unit)? = null

    /** Every installed voice, once the speech engine is up. */
    var voices by mutableStateOf<List<VoiceInfo>>(emptyList())
        private set

    fun start() {
        if (tts != null) return
        tts = TextToSpeech(context) { status ->
            if (status != TextToSpeech.SUCCESS) return@TextToSpeech
            ready = true
            voices = tts?.voices.orEmpty().map {
                VoiceInfo(
                    name = it.name,
                    language = speechLanguage(it.locale),
                    country = it.locale.country,
                    needsNetwork = it.isNetworkConnectionRequired,
                    installed = TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in it.features.orEmpty(),
                )
            }
            pending?.invoke()
            pending = null
        }
    }

    fun speak(text: String, prefs: LocalPrefs, locale: Locale) {
        start()
        val say = {
            tts?.let { t ->
                val voice = prefs.voice?.let { name -> t.voices.orEmpty().firstOrNull { it.name == name } }
                if (voice != null) t.voice = voice else t.language = locale
                t.setSpeechRate(speechRate(prefs.rate))
                t.speak(text, TextToSpeech.QUEUE_FLUSH, null, "navide-reply")
            }
            Unit
        }
        if (ready) say() else pending = say
    }

    fun shutdown() {
        tts?.shutdown()
        tts = null
        ready = false
    }
}

/** Speech engines name Mandarin "cmn"; the app's languages name it "zh". */
fun speechLanguage(locale: Locale): String = when (locale.language) {
    "cmn" -> "zh"
    else -> locale.language
}
