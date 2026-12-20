package dev.navide.mobile.ui

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.RadioButtonDefaults
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import dev.navide.mobile.NavideViewModel
import dev.navide.mobile.R
import dev.navide.mobile.local.APP_LANGUAGES
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.local.TextSize
import dev.navide.mobile.local.currentAppLanguage
import dev.navide.mobile.local.hasSystemLanguagePage
import dev.navide.mobile.local.pickLanguage
import dev.navide.mobile.local.speechLanguage
import dev.navide.mobile.local.voiceChoices
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.push.turnedNotificationOn

/** Settings → This phone: the subpages that open as their own page. */
enum class LocalPage { NotificationKinds, ReadAloud }

private fun kindLabel(kind: PaneEventKind): Int = when (kind) {
    PaneEventKind.Approval -> R.string.settings_local_notify_approvals
    PaneEventKind.Question -> R.string.settings_local_notify_questions
    PaneEventKind.Done -> R.string.settings_local_notify_finished
}

private fun textSizeLabel(size: TextSize): Int = when (size) {
    TextSize.System -> R.string.settings_local_text_size_system
    TextSize.Small -> R.string.settings_local_text_size_small
    TextSize.Standard -> R.string.settings_local_text_size_standard
    TextSize.Large -> R.string.settings_local_text_size_large
    TextSize.ExtraLarge -> R.string.settings_local_text_size_extra_large
}

@Composable
private fun LocalRow(title: String, subtitle: String? = null, chevron: Boolean = false, trailing: @Composable () -> Unit = {}, onClick: (() -> Unit)? = null) {
    val c = colors
    Row(
        Modifier.fillMaxWidth()
            .let { if (onClick != null) it.clickable(role = Role.Button, onClick = onClick) else it }
            .heightIn(min = 56.dp)
            .padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
            if (subtitle != null) Text(subtitle, fontSize = 14.sp, color = c.muted)
        }
        trailing()
        if (chevron) Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, contentDescription = null, tint = c.muted)
    }
}

@Composable
private fun SwitchRow(title: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    LocalRow(title, trailing = {
        Switch(
            checked = checked,
            onCheckedChange = onChange,
            colors = navideSwitchColors(),
        )
    }) { onChange(!checked) }
}

@Composable
private fun Divider() = HorizontalDivider(color = colors.border)

/** A list of choices with one picked; applied on OK. */
@Composable
private fun ChoiceDialog(title: String, options: List<String>, selected: Int, onPick: (Int) -> Unit, onDismiss: () -> Unit) {
    val c = colors
    var picked by remember { mutableIntStateOf(selected) }
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = c.card,
        title = { Text(title, color = c.text) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                options.forEachIndexed { i, label ->
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(selected = i == picked, role = Role.RadioButton) { picked = i },
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(16.dp),
                    ) {
                        RadioButton(selected = i == picked, onClick = null, colors = RadioButtonDefaults.colors(selectedColor = c.accent, unselectedColor = c.muted))
                        Text(label, fontSize = 16.sp, color = c.text)
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                onPick(picked)
                onDismiss()
            }) { Text(stringResource(R.string.settings_dialog_ok), color = c.accent, fontWeight = FontWeight.SemiBold) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(stringResource(R.string.settings_dialog_cancel), color = c.muted, fontWeight = FontWeight.SemiBold) }
        },
    )
}

/** Settings → This phone, under Appearance: language, notifications, sound, vibration, text size, read aloud. */
@Composable
fun LocalSettingsRows(vm: NavideViewModel, onOpen: (LocalPage) -> Unit) {
    val context = LocalContext.current
    val prefs = vm.localPrefs
    val follow = stringResource(R.string.settings_local_language_follow_phone)

    // The language can change on the phone's own page; read it again on return.
    var language by remember { mutableStateOf(currentAppLanguage(context)) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, e -> if (e == Lifecycle.Event.ON_RESUME) language = currentAppLanguage(context) }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    var languageDialog by rememberSaveable { mutableStateOf(false) }
    var textSizeDialog by rememberSaveable { mutableStateOf(false) }

    Divider()
    LocalRow(stringResource(R.string.settings_local_language), language?.name ?: follow, chevron = true, onClick = {
        if (hasSystemLanguagePage && !vm.debugInAppLanguage) {
            context.startActivity(Intent(Settings.ACTION_APP_LOCALE_SETTINGS, Uri.fromParts("package", context.packageName, null)))
        } else {
            languageDialog = true
        }
    })
    Divider()
    val kinds = prefs.notifiedKinds()
    val kindsSummary = if (kinds.isEmpty()) {
        stringResource(R.string.settings_off)
    } else {
        kinds.map { stringResource(kindLabel(it)) }.joinToString(stringResource(R.string.settings_local_list_separator))
    }
    LocalRow(stringResource(R.string.settings_local_notification_kinds), kindsSummary, chevron = true) { onOpen(LocalPage.NotificationKinds) }
    Divider()
    SwitchRow(stringResource(R.string.settings_local_sound), prefs.sound) { vm.updateLocalPrefs(prefs.copy(sound = it)) }
    Divider()
    SwitchRow(stringResource(R.string.settings_local_vibration), prefs.vibration) { vm.updateLocalPrefs(prefs.copy(vibration = it)) }
    Divider()
    LocalRow(stringResource(R.string.settings_local_text_size), stringResource(textSizeLabel(prefs.textSize))) { textSizeDialog = true }
    Divider()
    LocalRow(
        stringResource(R.string.settings_local_read_replies_aloud),
        stringResource(if (prefs.readAloud) R.string.settings_on else R.string.settings_off),
        chevron = true,
    ) { onOpen(LocalPage.ReadAloud) }

    if (languageDialog) {
        val selected = language?.let { APP_LANGUAGES.indexOf(it) + 1 } ?: 0
        ChoiceDialog(
            stringResource(R.string.settings_local_language),
            listOf(follow) + APP_LANGUAGES.map { it.name },
            selected,
            onPick = { i ->
                if (i != selected) {
                    pickLanguage(context, if (i == 0) null else APP_LANGUAGES[i - 1].tag)
                    (context as? Activity)?.recreate()
                }
            },
            onDismiss = { languageDialog = false },
        )
    }
    if (textSizeDialog) {
        ChoiceDialog(
            stringResource(R.string.settings_local_text_size),
            TextSize.entries.map { stringResource(textSizeLabel(it)) },
            prefs.textSize.ordinal,
            onPick = { vm.updateLocalPrefs(vm.localPrefs.copy(textSize = TextSize.entries[it])) },
            onDismiss = { textSizeDialog = false },
        )
    }
}

/** A subpage's bar: back, then the title. */
@Composable
private fun SubpageBar(title: String, onBack: () -> Unit) {
    val c = colors
    Column {
        Row(Modifier.fillMaxWidth().background(c.card).padding(end = 16.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.common_back), tint = c.accent)
            }
            Text(title, fontSize = 20.sp, fontWeight = FontWeight.Bold, color = c.text, modifier = Modifier.padding(start = 4.dp))
        }
        Divider()
    }
}

/** Settings → This phone → Notification kinds: which news gets a banner, a sound and a vibration. */
@Composable
fun NotificationKindsPage(prefs: LocalPrefs, onChange: (LocalPrefs) -> Unit, onBack: () -> Unit) {
    val c = colors
    // A kind turned on: ask to allow notifications (Android 13 and later); the switch changes either way.
    val askNotifications = rememberAskNotifications()
    val change: (LocalPrefs) -> Unit = { next ->
        if (turnedNotificationOn(prefs, next)) askNotifications()
        onChange(next)
    }
    Column(Modifier.fillMaxSize()) {
        SubpageBar(stringResource(R.string.settings_local_notification_kinds), onBack)
        Column(Modifier.fillMaxWidth().padding(16.dp).card(c)) {
            SwitchRow(stringResource(R.string.settings_local_notify_approvals), prefs.notifyApprovals) { change(prefs.copy(notifyApprovals = it)) }
            Divider()
            SwitchRow(stringResource(R.string.settings_local_notify_questions), prefs.notifyQuestions) { change(prefs.copy(notifyQuestions = it)) }
            Divider()
            SwitchRow(stringResource(R.string.settings_local_notify_finished), prefs.notifyFinished) { change(prefs.copy(notifyFinished = it)) }
        }
    }
}

/** Settings → This phone → Read replies aloud: on/off, voice, speed and a preview. */
@Composable
fun ReadAloudPage(vm: NavideViewModel, onBack: () -> Unit) {
    val c = colors
    val prefs = vm.localPrefs
    val reader = vm.replyReader
    LaunchedEffect(Unit) { reader.start() }
    val locale = LocalConfiguration.current.locales[0]
    val choices = voiceChoices(reader.voices, speechLanguage(locale), locale.country)
    val voiceN = @Composable { n: Int, network: Boolean ->
        val name = stringResource(R.string.settings_local_read_replies_aloud_voice_n, n)
        if (network) stringResource(R.string.settings_local_read_replies_aloud_voice_network, name) else name
    }
    val follow = stringResource(R.string.settings_local_language_follow_phone)
    var voiceDialog by rememberSaveable { mutableStateOf(false) }
    val sample = stringResource(R.string.settings_local_read_replies_aloud_sample)

    Column(Modifier.fillMaxSize()) {
        SubpageBar(stringResource(R.string.settings_local_read_replies_aloud), onBack)
        Column(Modifier.fillMaxWidth().padding(16.dp).card(c)) {
            SwitchRow(stringResource(R.string.settings_local_read_replies_aloud), prefs.readAloud) { vm.updateLocalPrefs(prefs.copy(readAloud = it)) }
            if (prefs.readAloud) {
                Divider()
                val current = choices.firstOrNull { it.name == prefs.voice }
                LocalRow(
                    stringResource(R.string.settings_local_read_replies_aloud_voice),
                    current?.let { voiceN(it.number, it.needsNetwork) } ?: follow,
                ) { voiceDialog = true }
                Divider()
                Column(Modifier.fillMaxWidth().padding(14.dp)) {
                    Text(stringResource(R.string.settings_local_read_replies_aloud_rate), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
                    Slider(
                        value = prefs.rate,
                        onValueChange = { vm.updateLocalPrefs(vm.localPrefs.copy(rate = it)) },
                        colors = SliderDefaults.colors(thumbColor = c.accent, activeTrackColor = c.accent, inactiveTrackColor = c.accent.copy(alpha = 0.15f)),
                    )
                }
                Divider()
                Text(
                    stringResource(R.string.settings_local_read_replies_aloud_preview),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = c.accent,
                    modifier = Modifier.fillMaxWidth().clickable(role = Role.Button) { vm.previewVoice(sample) }.heightIn(min = 56.dp).padding(14.dp),
                )
            }
        }
    }

    if (voiceDialog) {
        ChoiceDialog(
            stringResource(R.string.settings_local_read_replies_aloud_voice),
            listOf(follow) + choices.map { voiceN(it.number, it.needsNetwork) },
            choices.indexOfFirst { it.name == prefs.voice } + 1,
            onPick = { i -> vm.updateLocalPrefs(vm.localPrefs.copy(voice = if (i == 0) null else choices[i - 1].name)) },
            onDismiss = { voiceDialog = false },
        )
    }
}
