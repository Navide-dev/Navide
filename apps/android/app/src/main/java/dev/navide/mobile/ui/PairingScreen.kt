package dev.navide.mobile.ui

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import dev.navide.mobile.NavideViewModel
import dev.navide.mobile.R
import dev.navide.mobile.connection.MIN_DESKTOP_VERSION
import dev.navide.mobile.connection.MOCK_OFFER
import dev.navide.mobile.connection.PairError
import dev.navide.mobile.connection.PairErrorCode
import dev.navide.mobile.connection.PairSession
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.PairingGate
import dev.navide.mobile.pairing.cameraBlocked
import dev.navide.mobile.pairing.cameraBlockedAlready
import dev.navide.mobile.pairing.parseOffer
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

private sealed interface Step {
    data object Start : Step
    data object Scan : Step

    /** A navide://pair link waits for the user to choose Connect. */
    data class Confirm(val offer: PairOffer) : Step
    data object Contacting : Step
    data class Waiting(val code: String) : Step

    /** A pairing from a link: the user types the digits shown on the computer. */
    data object EnterDigits : Step

    /** The typed digits matched; waiting for Trust on the computer. */
    data object Confirming : Step
    data class Error(val message: Int) : Step

    /** Paired with another computer while already paired: [name] is the new one. */
    data class Done(val name: String) : Step
}

private fun errorText(code: PairErrorCode): Int = when (code) {
    PairErrorCode.RateLimited -> R.string.pairing_error_rate_limited
    PairErrorCode.InvalidCode -> R.string.pairing_error_invalid_code
    PairErrorCode.Expired -> R.string.pairing_error_expired
    PairErrorCode.TimedOut -> R.string.pairing_error_timed_out
    PairErrorCode.DesktopOffline -> R.string.pairing_error_desktop_offline
    PairErrorCode.Rejected -> R.string.pairing_error_rejected
    PairErrorCode.BadApproval -> R.string.pairing_error_bad_approval
    PairErrorCode.DesktopTooOld -> R.string.pairing_error_desktop_too_old
    PairErrorCode.PhoneLimit -> R.string.pairing_error_phone_limit
    PairErrorCode.Network -> R.string.pairing_error_network
}

private tailrec fun Context.activity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.activity()
    else -> null
}

/**
 * [cloudEntry]: the Navide Cloud sign-in button, or the signed-in account's row, below the scan button.
 * [another]: already paired, pairing another computer; [onClose] goes back to where it was opened.
 */
@Composable
fun PairingScreen(
    vm: NavideViewModel,
    notice: String?,
    another: Boolean = false,
    onClose: () -> Unit = {},
    cloudEntry: (@Composable () -> Unit)? = null,
) {
    val c = colors
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var step by remember { mutableStateOf<Step>(Step.Start) }
    var session by remember { mutableStateOf<PairSession?>(null) }
    var job by remember { mutableStateOf<Job?>(null) }
    var gate by remember { mutableStateOf<PairingGate?>(null) }
    var entry by remember { mutableStateOf("") }
    var scanned by remember { mutableStateOf(false) }
    var cameraGranted by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    // Refused for good: Android shows no prompt any more, so the button opens the app's system settings.
    var cameraRefused by rememberSaveable { mutableStateOf(false) }
    var rationaleBefore by remember { mutableStateOf(false) }
    fun rationale() = context.activity()?.let { ActivityCompat.shouldShowRequestPermissionRationale(it, Manifest.permission.CAMERA) } ?: true
    fun openAppSettings() =
        context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        cameraGranted = granted
        val after = rationale()
        cameraRefused = cameraBlocked(granted, after)
        if (cameraBlockedAlready(granted, rationaleBefore, after)) openAppSettings()
    }
    // Back from the system settings: take a camera allowed there.
    val lifecycle = LocalLifecycleOwner.current
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                cameraGranted = ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
            }
        }
        lifecycle.lifecycle.addObserver(observer)
        onDispose { lifecycle.lifecycle.removeObserver(observer) }
    }

    DisposableEffect(Unit) {
        onDispose {
            session?.cancel()
            gate?.end()
        }
    }

    // A pairing opened from a link shows no digits: the user types the computer's, and an
    // approval is only stored once they match (see PairingGate).
    fun begin(offer: PairOffer, linked: Boolean) {
        job = scope.launch {
            step = Step.Contacting
            try {
                val s = vm.startPairing(offer)
                session = s
                val g = PairingGate(s.code, entryRequired = linked) { c ->
                    vm.paired(c) { step = Step.Error(R.string.settings_reason_failed) }
                    if (another) step = Step.Done(c.desktops.firstOrNull()?.deviceName.orEmpty())
                }
                gate = g
                entry = ""
                step = if (linked) Step.EnterDigits else Step.Waiting(s.code)
                g.approved(s.approved.await())
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                gate?.end()
                step = Step.Error(errorText((e as? PairError)?.code ?: PairErrorCode.Network))
            } finally {
                session = null
            }
        }
    }

    // A navide://pair link never pairs on its own: it asks first, and only from the start or an
    // error, so it cannot take over a scan or a pairing under way (it is dropped then).
    val linked = vm.linkedOffer
    LaunchedEffect(linked) {
        if (linked == null) return@LaunchedEffect
        val offer = vm.takeLinkedOffer()
        if (offer != null && (step == Step.Start || step is Step.Error)) step = Step.Confirm(offer)
    }

    fun cancel() {
        gate?.end()
        session?.cancel()
        job?.cancel()
        step = Step.Start
    }

    if (step == Step.Scan && cameraGranted) {
        Box(Modifier.fillMaxSize().background(c.bg)) {
            QrScanner(
                onCode = { data ->
                    if (!scanned && step == Step.Scan) {
                        val offer = parseOffer(data)
                        if (offer == null) {
                            step = Step.Error(R.string.pairing_notNavideCode)
                        } else {
                            scanned = true
                            begin(offer, linked = false)
                        }
                    }
                },
                modifier = Modifier.fillMaxSize(),
            )
            Box(
                Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(start = 28.dp, end = 28.dp, bottom = 40.dp)
                    .card(c),
            ) {
                NavButton(stringResource(R.string.pairing_cancel), { step = Step.Start }, quiet = true)
            }
        }
        return
    }

    Column(Modifier.fillMaxSize()) {
        if (another && step !is Step.Done) {
            Header(stringResource(R.string.pairing_anotherTitle)) {
                cancel()
                onClose()
            }
        }
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(28.dp),
            verticalArrangement = Arrangement.spacedBy(18.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            val title = @Composable { text: String ->
                Text(text, fontSize = 24.sp, fontWeight = FontWeight.Bold, color = c.text, textAlign = TextAlign.Center)
            }
            val body = @Composable { text: String, danger: Boolean ->
                Text(text, fontSize = 16.sp, lineHeight = 23.sp, color = if (danger) c.danger else c.muted, textAlign = TextAlign.Center)
            }
            when (val s = step) {
                Step.Start -> if (another) {
                    body(stringResource(R.string.pairing_intro), false)
                    body(stringResource(R.string.pairing_keepsOthers), false)
                    NavButton(stringResource(R.string.pairing_scan), {
                        scanned = false
                        step = Step.Scan
                    })
                    NavButton(stringResource(R.string.pairing_cancel), onClose, quiet = true)
                } else {
                    title(stringResource(R.string.pairing_title))
                    if (notice != null) body(notice, true)
                    body(stringResource(R.string.pairing_intro), false)
                    NavButton(stringResource(R.string.pairing_scan), {
                        scanned = false
                        step = Step.Scan
                    })
                    if (vm.demo != null) NavButton(stringResource(R.string.pairing_demo), { begin(MOCK_OFFER, linked = false) }, quiet = true)
                    cloudEntry?.invoke()
                }
                Step.Scan -> {
                    body(stringResource(R.string.pairing_cameraNeeded), false)
                    NavButton(stringResource(R.string.pairing_allowCamera), {
                        if (cameraRefused) {
                            openAppSettings()
                        } else {
                            rationaleBefore = rationale()
                            askCamera.launch(Manifest.permission.CAMERA)
                        }
                    })
                    NavButton(stringResource(R.string.pairing_cancel), { step = Step.Start }, quiet = true)
                }
                is Step.Confirm -> {
                    title(stringResource(R.string.pairing_title))
                    Text(s.offer.name, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = c.text, textAlign = TextAlign.Center)
                    NavButton(stringResource(R.string.pairing_linkConnect), {
                        scanned = true
                        begin(s.offer, linked = true)
                    })
                    NavButton(stringResource(R.string.pairing_cancel), { step = Step.Start }, quiet = true)
                }
                Step.Contacting -> {
                    CircularProgressIndicator(color = c.accent)
                    body(stringResource(R.string.pairing_connecting), false)
                }
                is Step.Waiting -> {
                    title(stringResource(R.string.pairing_waitingTitle))
                    Text(
                        "${s.code.take(3)} ${s.code.drop(3)}",
                        fontSize = 44.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 6.sp,
                        color = c.text,
                        style = TextStyle(fontFeatureSettings = "tnum"),
                        modifier = Modifier.semantics { contentDescription = s.code.toList().joinToString(" ") },
                    )
                    body(stringResource(R.string.pairing_waitingBody), false)
                    CircularProgressIndicator(color = c.accent)
                    NavButton(stringResource(R.string.pairing_cancel), ::cancel, quiet = true)
                }
                Step.EnterDigits -> {
                    title(stringResource(R.string.pairing_enterDigits))
                    NavTextField(
                        entry,
                        { typed ->
                            entry = typed.filter(Char::isDigit).take(6)
                            if (entry.length == 6) {
                                if (gate?.enter(entry) == true) {
                                    step = Step.Confirming
                                } else {
                                    // Wrong digits end this pairing; say so and offer Try again.
                                    cancel()
                                    step = Step.Error(R.string.pairing_codeMismatch)
                                }
                                entry = ""
                            }
                        },
                        stringResource(R.string.pairing_digitsField),
                        Modifier.fillMaxWidth(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                    )
                    NavButton(stringResource(R.string.pairing_cancel), ::cancel, quiet = true)
                }
                Step.Confirming -> {
                    title(stringResource(R.string.pairing_waitingTitle))
                    CircularProgressIndicator(color = c.accent)
                    NavButton(stringResource(R.string.pairing_cancel), ::cancel, quiet = true)
                }
                is Step.Error -> {
                    // Only the too-old message names a version; the others take no argument.
                    body(stringResource(s.message, MIN_DESKTOP_VERSION), true)
                    NavButton(stringResource(R.string.pairing_tryAgain), { step = Step.Start })
                }
                is Step.Done -> {
                    Icon(Icons.Filled.CheckCircle, contentDescription = null, tint = c.accent, modifier = Modifier.size(56.dp))
                    title(stringResource(R.string.pairing_done, s.name))
                    body(stringResource(R.string.pairing_doneKeepsOthers), false)
                    NavButton(stringResource(R.string.pairing_finish), onClose)
                }
            }
        }
    }
}
