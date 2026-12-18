package dev.navide.mobile

import android.os.Bundle
import android.widget.FrameLayout
import android.widget.RemoteViews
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
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.viewinterop.AndroidView
import androidx.glance.GlanceTheme
import androidx.glance.appwidget.ExperimentalGlanceRemoteViewsApi
import androidx.glance.appwidget.GlanceRemoteViews
import dev.navide.mobile.crypto.toBase64Url
import java.security.SecureRandom
import kotlinx.serialization.json.Json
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
import dev.navide.mobile.widgets.WIDGET_RESYNC_AFTER_MS
import dev.navide.mobile.widgets.WIDGET_SYNC_STATE
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.WidgetSyncState
import dev.navide.mobile.widgets.glance.ResyncFace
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
 * - `--es resync on|off`: the widgets need to sync again, or not (saves a made-up K when there is none).
 * - `--ez previewResync true`: the resync notice at the small and the medium size.
 */
class AgentWidgetDebugActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val store = agentWidgetStore(this)
        intent.getStringExtra("seed")?.let { seed(File(filesDir, it)) }
        if (intent.getBooleanExtra("clear", false)) store.held().forEach { store.remove(it.id) }
        intent.getStringExtra("resync")?.let { forceResync(it == "on") }
        refreshAgentWidgets(this)
        if (intent.getBooleanExtra("previewResync", false)) {
            previewResync()
            return
        }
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

    private fun forceResync(on: Boolean) {
        val secure = SecureStore(this)
        val held = secure.loadWidgetKey() ?: WidgetKeyRecord(toBase64Url(ByteArray(32).also(SecureRandom()::nextBytes)), 1, "debug").also(secure::saveWidgetKey)
        val dir = agentWidgetStore(this).directory.apply { mkdirs() }
        val file = File(dir, WIDGET_SYNC_STATE)
        val json = Json { ignoreUnknownKeys = true }
        val state = runCatching { json.decodeFromString(WidgetSyncState.serializer(), file.readText()) }.getOrDefault(WidgetSyncState())
        val next = if (on) {
            state.copy(newerKe = held.ke + 1, newerKeSeenAt = System.currentTimeMillis() - WIDGET_RESYNC_AFTER_MS)
        } else {
            state.copy(newerKe = null, newerKeSeenAt = null)
        }
        file.writeText(json.encodeToString(WidgetSyncState.serializer(), next))
    }

    @OptIn(ExperimentalGlanceRemoteViewsApi::class)
    private fun previewResync() {
        enableEdgeToEdge()
        setContent {
            NavideTheme(dark = false) {
                val c = colors
                Column(
                    Modifier.fillMaxSize().background(c.bg).systemBarsPadding().verticalScroll(rememberScrollState()).padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    for ((label, dp) in listOf("small" to DpSize(150.dp, 150.dp), "medium" to DpSize(320.dp, 150.dp), "small 110" to DpSize(110.dp, 110.dp))) {
                        val context = LocalContext.current
                        val views by produceState<RemoteViews?>(null, dp) {
                            value = GlanceRemoteViews().compose(context, dp) { GlanceTheme { ResyncFace(null) } }.remoteViews
                        }
                        AndroidView(
                            factory = { FrameLayout(it) },
                            update = { frame ->
                                frame.removeAllViews()
                                views?.let { frame.addView(it.apply(frame.context, frame)) }
                            },
                            modifier = Modifier.requiredSize(dp.width, dp.height),
                        )
                        Text(label, fontSize = 11.sp, color = c.muted)
                    }
                }
            }
        }
    }

    private fun seed(dir: File) {
        val store = agentWidgetStore(this)
        store.held().forEach { store.remove(it.id) }
        val by = SecureStore(this).loadCredentials().firstOrNull()?.desktops?.firstOrNull()?.deviceId
        val now = System.currentTimeMillis()
        val ago = listOf(3L, 12L, 40L, 58L, 120L)
        (dir.listFiles() ?: emptyArray()).filter { it.name.endsWith(".json") }.sortedBy { it.name }.forEachIndexed { i, f ->
            store.save(f.readBytes(), AgentWidgetMeta(by = by, agent = "release · codex", updatedAt = now - ago[i % ago.size] * 60_000))
        }
    }
}
