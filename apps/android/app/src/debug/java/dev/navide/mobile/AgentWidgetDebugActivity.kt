package dev.navide.mobile

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.identity.SecureStore
import dev.navide.mobile.ui.AgentWidgetPreview
import dev.navide.mobile.ui.NavideTheme
import dev.navide.mobile.ui.colors
import dev.navide.mobile.widgets.AgentWidgetMeta
import dev.navide.mobile.widgets.AgentWidgetParse
import dev.navide.mobile.widgets.AgentWidgetSize
import dev.navide.mobile.widgets.glance.agentWidgetStore
import dev.navide.mobile.widgets.glance.refreshAgentWidgets
import dev.navide.mobile.widgets.parseAgentWidget
import java.io.File
import kotlinx.serialization.json.JsonObject

/**
 * Debug builds only, for screenshots: definitions copied into the app's files
 * (`run-as … cp`) are drawn with the home-screen widget's own Glance code, or
 * put in the store as if a paired computer had sent them.
 *
 * - `--es preview <dir>`: every definition in files/<dir>, at the small and the medium size.
 * - `--es seed <dir>`: the store holds exactly those, a few minutes apart; `--ez clear true` empties it.
 */
class AgentWidgetDebugActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = agentWidgetStore(this)
        intent.getStringExtra("seed")?.let { seed(File(filesDir, it)) }
        if (intent.getBooleanExtra("clear", false)) store.held().forEach { store.remove(it.id) }
        refreshAgentWidgets(this)
        val dir = intent.getStringExtra("preview")?.let { File(filesDir, it) }
        if (dir == null) {
            finish()
            return
        }
        val items = (dir.listFiles() ?: emptyArray()).filter { it.name.endsWith(".json") }.sortedBy { it.name }
            .map { it.name to parseAgentWidget(it.readBytes()) }
        enableEdgeToEdge()
        setContent {
            NavideTheme(dark = false) {
                val c = colors
                Column(
                    Modifier.fillMaxSize().background(c.bg).systemBarsPadding().verticalScroll(rememberScrollState()).padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    for ((name, parse) in items) {
                        Text(name, fontSize = 12.sp, fontFamily = FontFamily.Monospace, color = c.muted)
                        val data = (parse as? AgentWidgetParse.Widget)?.definition?.dataInForce(System.currentTimeMillis(), null) ?: JsonObject(emptyMap())
                        Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            for (size in listOf(AgentWidgetSize.Small, AgentWidgetSize.Medium)) {
                                Column(horizontalAlignment = Alignment.Start) {
                                    AgentWidgetPreview(parse, data, size)
                                    Text(size.key, fontSize = 11.sp, color = c.muted)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    private fun seed(dir: File) {
        val store = agentWidgetStore(this)
        store.held().forEach { store.remove(it.id) }
        val by = SecureStore(this).loadCredential()?.desktops?.firstOrNull()?.deviceId
        val now = System.currentTimeMillis()
        val ago = listOf(3L, 12L, 40L, 58L, 120L)
        (dir.listFiles() ?: emptyArray()).filter { it.name.endsWith(".json") }.sortedBy { it.name }.forEachIndexed { i, f ->
            store.save(f.readBytes(), AgentWidgetMeta(by = by, agent = "release · codex", updatedAt = now - ago[i % ago.size] * 60_000))
        }
    }
}
