package dev.navide.mobile.widgets.glance

import android.app.AlarmManager
import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.glance.GlanceId
import androidx.glance.GlanceTheme
import androidx.glance.action.Action
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.SizeMode
import androidx.glance.appwidget.action.actionStartActivity
import androidx.glance.appwidget.provideContent
import androidx.glance.appwidget.updateAll
import dev.navide.mobile.MainActivity
import dev.navide.mobile.identity.SecureStore
import dev.navide.mobile.widgets.AGENT_WIDGETS_ROUTE
import dev.navide.mobile.widgets.AgentWidgetParse
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.HomeWidgetFace
import dev.navide.mobile.widgets.PAIR_ANOTHER_ROUTE
import dev.navide.mobile.widgets.WidgetRefresher
import dev.navide.mobile.widgets.WidgetResyncStatus
import dev.navide.mobile.widgets.WidgetWrites
import dev.navide.mobile.widgets.agentWidgetRoute
import dev.navide.mobile.widgets.homeWidgetFace
import dev.navide.mobile.widgets.nextTimelineAt
import dev.navide.mobile.widgets.nextWidgetWakeAt
import dev.navide.mobile.widgets.requestWidgetRedraw
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

fun agentWidgetStore(context: Context) = AgentWidgetStore(File(context.filesDir, AgentWidgetStore.DIRECTORY))

/** Whether the widgets need to sync again, read from what the sync saved. */
fun widgetResyncStatus(context: Context): WidgetResyncStatus {
    val app = context.applicationContext
    return WidgetResyncStatus(File(app.filesDir, AgentWidgetStore.DIRECTORY), { SecureStore(app).loadWidgetKey()?.ke })
}

/** Opens one of the in-app routes a widget may lead to; anything else opens nothing. */
fun routeAction(context: Context, route: String): Action? = agentWidgetRoute(route)?.let { routeTo(context, it) }

private fun routeTo(context: Context, route: String): Action =
    actionStartActivity(Intent(Intent.ACTION_VIEW, Uri.parse(route), context, MainActivity::class.java))

/** The home-screen Agent widget: shows the agent widget the user picked for it. */
class AgentGlanceWidget : GlanceAppWidget() {
    override val sizeMode = SizeMode.Responsive(setOf(SMALL, MEDIUM))

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        val appWidgetId = GlanceAppWidgetManager(context).getAppWidgetId(id)
        provideContent {
            // Read on every composition, so an update shows what the store holds now.
            val store = agentWidgetStore(context)
            when (val face = homeWidgetFace(store, appWidgetId, widgetResyncStatus(context))) {
                HomeWidgetFace.Resync -> GlanceTheme { ResyncFace(routeTo(context, AGENT_WIDGETS_ROUTE)) }
                HomeWidgetFace.NeedsAnotherComputer -> GlanceTheme { NeedsAnotherComputerFace(routeTo(context, AGENT_WIDGETS_ROUTE)) }
                HomeWidgetFace.UnknownComputer -> GlanceTheme { UnknownComputerFace(routeTo(context, PAIR_ANOTHER_ROUTE)) }
                is HomeWidgetFace.Placed -> {
                    val parse = face.parse
                    val data = (parse as? AgentWidgetParse.Widget)?.definition?.let { it.dataInForce(System.currentTimeMillis(), store.kvValue(it.dataRef)) }
                        ?: JsonObject(emptyMap())
                    val tap = when (parse) {
                        is AgentWidgetParse.Widget -> routeAction(context, parse.definition.route)
                        null -> actionStartActivity(pickIntent(context, appWidgetId))
                        else -> null
                    }
                    GlanceTheme { AgentWidgetFace(parse, data, tap) }
                }
            }
        }
    }

    companion object {
        /** About 2×2 and 4×2 cells (protocol.md, "Definition"). */
        val SMALL = DpSize(110.dp, 110.dp)
        val MEDIUM = DpSize(250.dp, 110.dp)
    }
}

/** The picker for one home-screen widget. */
fun pickIntent(context: Context, appWidgetId: Int): Intent =
    Intent(context, AgentWidgetPickActivity::class.java)
        .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, appWidgetId)
        .setData(Uri.parse("navide-widget-pick:$appWidgetId"))
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

class AgentWidgetReceiver : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = AgentGlanceWidget()

    override fun onUpdate(context: Context, appWidgetManager: AppWidgetManager, appWidgetIds: IntArray) {
        // The timeline wake, also when the resync notice turns on with time while the app is closed.
        requestWidgetRedraw()
        super.onUpdate(context, appWidgetManager, appWidgetIds)
        scheduleTimeline(context)
    }

    override fun onDeleted(context: Context, appWidgetIds: IntArray) {
        super.onDeleted(context, appWidgetIds)
        val store = agentWidgetStore(context)
        WidgetWrites.writeBlocking { for (id in appWidgetIds) store.place(id, null) }
    }
}

/** Redraws every Agent widget on the home screen, and wakes them again at the next timeline entry. */
class GlanceWidgetRefresher(private val context: Context) : WidgetRefresher {
    override suspend fun refresh() {
        requestWidgetRedraw()
        AgentGlanceWidget().updateAll(context)
        scheduleTimeline(context)
    }
}

private val refreshScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

/** For callers outside a coroutine: the store changed, redraw. */
fun refreshAgentWidgets(context: Context) {
    val app = context.applicationContext
    refreshScope.launch { GlanceWidgetRefresher(app).refresh() }
}

/**
 * Asks to be woken when the next timeline entry of a placed widget begins, so
 * countdowns and schedules change while the app is closed. Inexact: the system
 * may batch it.
 */
fun scheduleTimeline(context: Context) {
    val store = agentWidgetStore(context)
    val placed = store.placements()
    val definitions = placed.values.toSet().mapNotNull { (store.load(it) as? AgentWidgetParse.Widget)?.definition }
    val ids = AppWidgetManager.getInstance(context).getAppWidgetIds(ComponentName(context, AgentWidgetReceiver::class.java))
    val intent = Intent(context, AgentWidgetReceiver::class.java)
        .setAction(AppWidgetManager.ACTION_APPWIDGET_UPDATE)
        .putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids)
    val pending = PendingIntent.getBroadcast(context, 0, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    val alarms = context.getSystemService(AlarmManager::class.java) ?: return
    val now = System.currentTimeMillis()
    // Also when the widgets need to sync again, so the notice shows on time while the app is closed.
    val at = nextWidgetWakeAt(nextTimelineAt(definitions, now), widgetResyncStatus(context).dueAt(), now)
    if (at == null || ids.isEmpty()) alarms.cancel(pending) else alarms.set(AlarmManager.RTC, at, pending)
}
