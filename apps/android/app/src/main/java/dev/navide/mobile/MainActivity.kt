package dev.navide.mobile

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
    }

    /** Back in the foreground: reconnect now instead of waiting out the backoff. */
    override fun onStart() {
        super.onStart()
        vm.resume()
    }
}
