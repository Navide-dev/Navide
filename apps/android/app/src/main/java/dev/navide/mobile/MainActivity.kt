package dev.navide.mobile

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import dev.navide.mobile.ui.AppRoot
import dev.navide.mobile.ui.NavideTheme

class MainActivity : ComponentActivity() {
    private val vm: NavideViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { NavideTheme { AppRoot(vm) } }
        if (savedInstanceState == null) vm.offerLink(intent?.dataString)
    }

    /** A navide://pair link opened while the app is running (launchMode singleTop). */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        vm.offerLink(intent.dataString)
    }

    /** Back in the foreground: reconnect now instead of waiting out the backoff. */
    override fun onStart() {
        super.onStart()
        vm.resume()
    }
}
