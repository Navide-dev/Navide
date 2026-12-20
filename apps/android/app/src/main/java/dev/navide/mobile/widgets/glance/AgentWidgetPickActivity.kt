package dev.navide.mobile.widgets.glance

import android.appwidget.AppWidgetManager
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.R
import dev.navide.mobile.identity.SecureStore
import dev.navide.mobile.identity.pairedDesktops
import dev.navide.mobile.ui.AgentWidgetListRow
import dev.navide.mobile.ui.NavideTheme
import dev.navide.mobile.ui.card
import dev.navide.mobile.ui.colors
import dev.navide.mobile.widgets.WidgetWrites

/**
 * Picks which agent widget a home-screen Agent widget shows: opened when the
 * widget is added, when it is reconfigured (Android 12+, touch and hold), and
 * when a widget with none picked is tapped. Leaving without picking still
 * places the widget; it then asks to be tapped.
 */
class AgentWidgetPickActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val appWidgetId = intent?.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID)
            ?: AppWidgetManager.INVALID_APPWIDGET_ID
        if (appWidgetId == AppWidgetManager.INVALID_APPWIDGET_ID) {
            finish()
            return
        }
        setResult(RESULT_OK, Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId))
        val store = agentWidgetStore(this)
        // A widget signed by a computer this phone has not paired with is not offered.
        val unknown = widgetResyncStatus(this).unknownWidgets
        val held = store.held(resources.configuration.locales[0]).filter { it.id !in unknown }
        val desktops = pairedDesktops(SecureStore(this).loadCredentials())
        enableEdgeToEdge()
        setContent {
            NavideTheme {
                val c = colors
                Column(
                    Modifier.fillMaxSize().background(c.bg).systemBarsPadding().verticalScroll(rememberScrollState()).padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text(stringResource(R.string.settings_local_agent_widgets), fontSize = 22.sp, fontWeight = FontWeight.Bold, color = c.text)
                    if (held.isEmpty()) {
                        Text(stringResource(R.string.agentWidgets_empty), fontSize = 16.sp, color = c.muted, modifier = Modifier.fillMaxWidth().card(c).padding(14.dp))
                    } else {
                        Column(Modifier.fillMaxWidth().card(c)) {
                            held.forEachIndexed { i, w ->
                                if (i > 0) HorizontalDivider(color = c.border, modifier = Modifier.padding(start = 90.dp))
                                AgentWidgetListRow(w, desktops, store::kvValue) {
                                    WidgetWrites.writeBlocking { store.place(appWidgetId, w.id) }
                                    refreshAgentWidgets(this@AgentWidgetPickActivity)
                                    finish()
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
