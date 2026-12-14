package dev.navide.mobile.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import dev.navide.mobile.NavideViewModel
import dev.navide.mobile.R
import dev.navide.mobile.connection.MOCK_OFFER
import dev.navide.mobile.connection.PairError
import dev.navide.mobile.connection.PairErrorCode
import dev.navide.mobile.connection.PairSession
import dev.navide.mobile.pairing.PairOffer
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
    data class Error(val message: Int) : Step
}

private fun errorText(code: PairErrorCode): Int = when (code) {
    PairErrorCode.RateLimited -> R.string.pairing_error_rate_limited
    PairErrorCode.InvalidCode -> R.string.pairing_error_invalid_code
    PairErrorCode.Expired -> R.string.pairing_error_expired
    PairErrorCode.TimedOut -> R.string.pairing_error_timed_out
    PairErrorCode.DesktopOffline -> R.string.pairing_error_desktop_offline
    PairErrorCode.Rejected -> R.string.pairing_error_rejected
    PairErrorCode.BadApproval -> R.string.pairing_error_bad_approval
    PairErrorCode.Network -> R.string.pairing_error_network
}

@Composable
fun PairingScreen(vm: NavideViewModel, notice: String?) {
    val c = colors
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var step by remember { mutableStateOf<Step>(Step.Start) }
    var session by remember { mutableStateOf<PairSession?>(null) }
    var job by remember { mutableStateOf<Job?>(null) }
    var scanned by remember { mutableStateOf(false) }
    var cameraGranted by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED)
    }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { cameraGranted = it }

    DisposableEffect(Unit) { onDispose { session?.cancel() } }

    fun begin(offer: PairOffer) {
        job = scope.launch {
            step = Step.Contacting
            try {
                val s = vm.startPairing(offer)
                session = s
                step = Step.Waiting(s.code)
                vm.paired(s.approved.await())
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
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
                            begin(offer)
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
            Step.Start -> {
                title(stringResource(R.string.pairing_title))
                if (notice != null) body(notice, true)
                body(stringResource(R.string.pairing_intro), false)
                NavButton(stringResource(R.string.pairing_scan), {
                    scanned = false
                    step = Step.Scan
                })
                if (vm.demo != null) NavButton(stringResource(R.string.pairing_demo), { begin(MOCK_OFFER) }, quiet = true)
            }
            Step.Scan -> {
                body(stringResource(R.string.pairing_cameraNeeded), false)
                NavButton(stringResource(R.string.pairing_allowCamera), { askCamera.launch(Manifest.permission.CAMERA) })
                NavButton(stringResource(R.string.pairing_cancel), { step = Step.Start }, quiet = true)
            }
            is Step.Confirm -> {
                title(stringResource(R.string.pairing_title))
                Text(s.offer.desktopId, fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = c.text, textAlign = TextAlign.Center)
                NavButton(stringResource(R.string.pairing_linkConnect), {
                    scanned = true
                    begin(s.offer)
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
            is Step.Error -> {
                body(stringResource(s.message), true)
                NavButton(stringResource(R.string.pairing_tryAgain), { step = Step.Start })
            }
        }
    }
}
