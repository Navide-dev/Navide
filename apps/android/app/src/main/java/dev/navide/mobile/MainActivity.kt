package dev.navide.mobile

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Density
import dev.navide.mobile.connection.MIN_MOBILE_PROTOCOL
import dev.navide.mobile.local.inPickedLanguage
import dev.navide.mobile.push.pushRoute
import dev.navide.mobile.ui.AppRoot
import dev.navide.mobile.ui.Appearance
import dev.navide.mobile.ui.NavideTheme
import dev.navide.mobile.ui.applyNightMode

class MainActivity : ComponentActivity() {
    private val vm: NavideViewModel by viewModels()

    /** Android 12 and earlier: the language picked in the app. */
    override fun attachBaseContext(newBase: Context) {
        super.attachBaseContext(newBase.inPickedLanguage())
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (BuildConfig.DEBUG && intent?.getBooleanExtra("debugInAppLanguage", false) == true) vm.debugInAppLanguage = true
        // Debug builds, for screenshots with the stand-in Navide Cloud: start signed in or out, on one of its pages.
        if (BuildConfig.DEBUG && savedInstanceState == null) {
            intent?.getStringExtra("cloudSignedIn")?.let { if (vm.cloud == null) vm.cloudSignIn(it, "demo") {} }
            if (intent?.getBooleanExtra("cloudSignedOut", false) == true) vm.cloudSignOut()
            vm.debugCloudScreen = intent?.getStringExtra("cloudScreen")
            vm.debugWidgetSpace = intent?.getStringExtra("demoWidgetSpace")
            vm.debugNoKey = intent?.getBooleanExtra("demoNoKey", false) == true
            vm.debugHideDemo = intent?.getBooleanExtra("demoHideRows", false) == true
        }
        debugDemoDesktop(intent)
        // Before the first frame: the window behind the UI takes the app's
        // theme, not the system's, and the system learns it for next launch.
        vm.appearance.applyNightMode(this)
        if (vm.appearance != Appearance.System) {
            window.setBackgroundDrawable(ColorDrawable(if (vm.appearance == Appearance.Dark) DARK_BG else LIGHT_BG))
        }
        enableEdgeToEdge()
        setContent {
            val dark = when (vm.appearance) {
                Appearance.System -> isSystemInDarkTheme()
                Appearance.Light -> false
                Appearance.Dark -> true
            }
            // System bar icons follow the app's theme, not only the system's.
            DisposableEffect(dark) {
                enableEdgeToEdge(
                    SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT) { dark },
                    SystemBarStyle.auto(LIGHT_SCRIM, DARK_SCRIM) { dark },
                )
                onDispose {}
            }
            NavideTheme(dark) {
                // The text size picked on this phone replaces the phone's own font scale.
                val density = LocalDensity.current
                val scale = vm.localPrefs.textSize.scale
                CompositionLocalProvider(LocalDensity provides if (scale == null) density else Density(density.density, scale)) {
                    AppRoot(vm)
                }
            }
        }
        if (savedInstanceState == null) {
            vm.offerLink(intent?.dataString)
            vm.openLink(intent?.dataString ?: pushLink(intent))
        }
    }

    /** A navide://pair link, or a widget's route, opened while the app is running (launchMode singleTop). */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        debugDemoDesktop(intent)
        vm.offerLink(intent.dataString)
        vm.openLink(intent.dataString ?: pushLink(intent))
    }

    /**
     * A push notification the system showed itself (one with a notification block that arrived while the
     * app was in the background, which the app cannot filter): its data comes as extras, used only for where to go.
     */
    private fun pushLink(intent: Intent?): String? {
        val extras = intent?.extras?.takeIf { it.getString("kind") != null } ?: return null
        return pushRoute(extras.keySet().mapNotNull { k -> extras.getString(k)?.let { k to it } }.toMap())
    }

    /**
     * Debug builds, for screenshots: `demoDesktopOld` true makes the demo computer
     * report no mobileProtocol (Navide too old), false the current one again.
     * `demoNeedsAnotherComputer` true puts the demo's widgets in "needs to pair
     * another computer" (signed in to Navide Cloud, the sync running), false out.
     * `demoUnknownComputer` marks that widget id as from a computer not paired
     * yet; an empty value clears the marks. `demoPermissionCards` true adds the
     * plain-words permission prompts and cards of the debug extras.
     * `demoDesktopNoE2e` true shows the demo computer as reached without E2E;
     * `demoE2eUnavailable` true refuses sends as when its E2E key is missing;
     * `demoDesktopKeyChanged` true shows its E2E key as changed (pair again) and
     * refuses sends for it; `demoPinUnreadable` true shows its pin as unreadable;
     * `demoE2eRebuilt` true shows the notice that the pairing data was rebuilt;
     * `demoNoResult` true never answers sends or answers, so they read as unknown.
     */
    private fun debugDemoDesktop(intent: Intent?) {
        if (!BuildConfig.DEBUG || intent == null) return
        if (intent.hasExtra("demoNeedsAnotherComputer")) vm.debugNeedsAnotherComputer(intent.getBooleanExtra("demoNeedsAnotherComputer", false))
        intent.getStringExtra("demoSecondComputer")?.let(vm::debugSecondComputer)
        intent.getStringExtra("demoRemovedComputer")?.let(vm::debugRemovedComputer)
        intent.getStringExtra("demoUnknownComputer")?.let { vm.debugUnknownComputer(it.ifEmpty { null }) }
        if (intent.getBooleanExtra("demoPairAnother", false)) vm.pairAnotherComputer()
        if (intent.getBooleanExtra("demoPermissionCards", false)) vm.demo?.showPermissionCards()
        if (intent.hasExtra("demoDesktopNoE2e")) vm.debugDesktopNoE2e = intent.getBooleanExtra("demoDesktopNoE2e", false)
        if (intent.hasExtra("demoDesktopKeyChanged")) {
            vm.debugDesktopKeyChanged = intent.getBooleanExtra("demoDesktopKeyChanged", false)
            vm.demo?.e2eKeyChanged = vm.debugDesktopKeyChanged
        }
        if (intent.hasExtra("demoPinUnreadable")) vm.debugPinUnreadable = intent.getBooleanExtra("demoPinUnreadable", false)
        if (intent.hasExtra("demoNoResult")) vm.demo?.noResult = intent.getBooleanExtra("demoNoResult", false)
        if (intent.hasExtra("demoE2eRebuilt")) vm.debugE2eRebuilt = intent.getBooleanExtra("demoE2eRebuilt", false)
        if (intent.getBooleanExtra("demoUnpairNotSaved", false)) vm.debugUnpairNotSaved()
        if (intent.getBooleanExtra("demoUnpairOneNotSaved", false)) vm.debugUnpairOneNotSaved()
        if (intent.hasExtra("demoE2eUnavailable")) vm.demo?.e2eUnavailable = intent.getBooleanExtra("demoE2eUnavailable", false)
        if (!intent.hasExtra("demoDesktopOld")) return
        vm.demo?.desktopProtocol = if (intent.getBooleanExtra("demoDesktopOld", false)) null else MIN_MOBILE_PROTOCOL
    }

    private companion object {
        /** The scrims enableEdgeToEdge() uses by default. */
        val LIGHT_SCRIM = Color.argb(0xe6, 0xFF, 0xFF, 0xFF)
        val DARK_SCRIM = Color.argb(0x80, 0x1b, 0x1b, 0x1b)

        /** res/values(-night)/colors.xml `bg`. */
        val LIGHT_BG = Color.rgb(0xF6, 0xF6, 0xF4)
        val DARK_BG = Color.rgb(0x11, 0x11, 0x13)
    }

    /** Back in the foreground: reconnect now instead of waiting out the backoff. */
    override fun onStart() {
        super.onStart()
        vm.resume()
    }
}
