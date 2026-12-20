package dev.navide.mobile.ui

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.google.firebase.FirebaseApp
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import dev.navide.mobile.push.needsNotificationPermission
import dev.navide.mobile.push.pushUsable

/**
 * Asks to allow notifications (Android 13 and later) when not allowed yet. The
 * answer changes nothing else: without it the app works as before, with no
 * notifications outside it.
 */
@Composable
fun rememberAskNotifications(): () -> Unit {
    val context = LocalContext.current
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {}
    return {
        val granted = ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        if (needsNotificationPermission(Build.VERSION.SDK_INT, granted)) launcher.launch(Manifest.permission.POST_NOTIFICATIONS)
    }
}

/** Whether notifications reach the phone while the app is closed; read again each time the app comes back. */
@Composable
fun rememberPushUsable(): Boolean {
    val context = LocalContext.current
    fun read() = pushUsable(
        FirebaseApp.getApps(context).isNotEmpty(),
        Build.VERSION.SDK_INT,
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED,
    )
    var usable by remember { mutableStateOf(read()) }
    val lifecycle = LocalLifecycleOwner.current
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_RESUME) usable = read() }
        lifecycle.lifecycle.addObserver(observer)
        onDispose { lifecycle.lifecycle.removeObserver(observer) }
    }
    return usable
}
