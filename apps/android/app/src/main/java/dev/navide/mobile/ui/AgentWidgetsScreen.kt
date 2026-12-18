package dev.navide.mobile.ui

import android.text.format.DateUtils
import android.widget.FrameLayout
import android.widget.RemoteViews
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.glance.GlanceTheme
import androidx.glance.appwidget.ExperimentalGlanceRemoteViewsApi
import androidx.glance.appwidget.GlanceRemoteViews
import dev.navide.mobile.R
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.widgets.AgentWidgetMeta
import dev.navide.mobile.widgets.AgentWidgetParse
import dev.navide.mobile.widgets.AgentWidgetSize
import dev.navide.mobile.widgets.HeldAgentWidget
import dev.navide.mobile.widgets.glance.AgentWidgetFace
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** The data a held widget shows now. */
fun HeldAgentWidget.dataNow(kvValue: (String?) -> JsonElement?): JsonElement =
    (parse as? AgentWidgetParse.Widget)?.definition?.let { it.dataInForce(System.currentTimeMillis(), kvValue(it.dataRef)) } ?: JsonObject(emptyMap())

/** Each size as the widget's page draws it, in dp. */
private fun faceSize(size: AgentWidgetSize): DpSize = if (size == AgentWidgetSize.Medium) DpSize(320.dp, 150.dp) else DpSize(150.dp, 150.dp)

/** A widget's face drawn by the same Glance code as on the home screen. */
@OptIn(ExperimentalGlanceRemoteViewsApi::class)
@Composable
fun AgentWidgetPreview(parse: AgentWidgetParse, data: JsonElement, size: AgentWidgetSize, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val dp = faceSize(size)
    val views by produceState<RemoteViews?>(null, parse, data, size) {
        value = GlanceRemoteViews().compose(context, dp) { GlanceTheme { AgentWidgetFace(parse, data, null) } }.remoteViews
    }
    AndroidView(
        factory = { FrameLayout(it) },
        update = { frame ->
            frame.removeAllViews()
            views?.let { frame.addView(it.apply(frame.context, frame)) }
        },
        modifier = modifier.requiredSize(dp.width, dp.height),
    )
}

/** A widget's face scaled down to a list row. */
@Composable
fun AgentWidgetThumbnail(widget: HeldAgentWidget, data: JsonElement) {
    val size = if (AgentWidgetSize.Small in widget.sizes) AgentWidgetSize.Small else widget.sizes.firstOrNull() ?: AgentWidgetSize.Small
    val scale = 64f / faceSize(size).width.value
    Box(Modifier.size(64.dp).clip(CardShape), contentAlignment = Alignment.Center) {
        AgentWidgetPreview(widget.parse, data, size, Modifier.graphicsLayer(scaleX = scale, scaleY = scale))
    }
}

/** Which computer and agent a widget came from, as one line; null when unknown. */
fun agentWidgetSource(meta: AgentWidgetMeta?, desktops: List<PairedDesktop>): String? {
    val computer = meta?.by?.let { by -> desktops.firstOrNull { it.deviceId == by }?.deviceName }
    return listOfNotNull(computer, meta?.agent).takeIf { it.isNotEmpty() }?.joinToString(" · ")
}

@Composable
private fun Header(title: String, onBack: () -> Unit) {
    val c = colors
    Row(Modifier.fillMaxWidth().padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) {
            Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.common_back), tint = c.accent)
        }
        Text(title, fontSize = 20.sp, fontWeight = FontWeight.Bold, color = c.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Settings → This phone: the row that opens the agent widgets, with how many there are (or "Not signed in"). */
@Composable
fun AgentWidgetsRow(count: Int, signedIn: Boolean, onClick: () -> Unit) {
    val c = colors
    Row(
        Modifier.fillMaxWidth().card(c).clickable(role = Role.Button, onClick = onClick).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(stringResource(R.string.settings_local_agent_widgets), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text, modifier = Modifier.weight(1f))
        Text(if (signedIn) count.toString() else stringResource(R.string.cloud_signedOut), fontSize = 15.sp, color = c.muted, modifier = Modifier.padding(end = 10.dp))
        Text("▸", fontSize = 16.sp, color = c.muted)
    }
}

/** Settings → Agent widgets: every widget agents made, by title; signed out, the way to sign in. */
@Composable
fun AgentWidgetsList(
    signedIn: Boolean,
    onSignIn: () -> Unit,
    held: List<HeldAgentWidget>,
    desktops: List<PairedDesktop>,
    kvValue: (String?) -> JsonElement?,
    onBack: () -> Unit,
    onOpen: (String) -> Unit,
    needsResync: Boolean,
    needsAnotherComputer: Boolean,
    onPairAnotherComputer: () -> Unit,
) {
    val c = colors
    Column(Modifier.fillMaxSize()) {
        Header(stringResource(R.string.settings_local_agent_widgets), onBack)
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            val notice = agentWidgetsNotice(needsResync, needsAnotherComputer)
            when (notice) {
                AgentWidgetsNotice.NeedsAnotherComputer -> NeedsAnotherComputerCard(onPairAnotherComputer)
                AgentWidgetsNotice.Resync -> ResyncCard()
                null -> {}
            }
            if (!signedIn) {
                AgentWidgetsSignedOut(onSignIn)
                return@Column
            }
            if (held.isEmpty()) {
                if (showsEmptyNote(notice)) Text(stringResource(R.string.agentWidgets_empty), fontSize = 16.sp, color = c.muted, modifier = Modifier.fillMaxWidth().card(c).padding(14.dp))
            } else {
                Column(Modifier.fillMaxWidth().card(c)) {
                    held.forEachIndexed { i, w ->
                        if (i > 0) HorizontalDivider(color = c.border, modifier = Modifier.padding(start = 90.dp))
                        AgentWidgetListRow(w, desktops, kvValue) { onOpen(w.id) }
                    }
                }
            }
            Text(stringResource(R.string.agentWidgets_footer), fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(horizontal = 4.dp))
        }
    }
}

/** The notice at the top of the Agent widgets page. */
enum class AgentWidgetsNotice { NeedsAnotherComputer, Resync }

/** Needing another computer is shown over needing to sync again: only pairing another computer can end it. */
fun agentWidgetsNotice(needsResync: Boolean, needsAnotherComputer: Boolean): AgentWidgetsNotice? = when {
    needsAnotherComputer -> AgentWidgetsNotice.NeedsAnotherComputer
    needsResync -> AgentWidgetsNotice.Resync
    else -> null
}

/** "No widgets yet" under [notice]: left out under the needs-another-computer card, which already says why. */
fun showsEmptyNote(notice: AgentWidgetsNotice?): Boolean = notice != AgentWidgetsNotice.NeedsAnotherComputer

/** At the top of the Agent widgets page while this phone needs to pair another computer. */
@Composable
private fun NeedsAnotherComputerCard(onPair: () -> Unit) {
    val c = colors
    Column(
        Modifier.fillMaxWidth().card(c).padding(horizontal = 20.dp, vertical = 28.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Icon(painterResource(R.drawable.aw_icon_warning), contentDescription = null, tint = c.attention, modifier = Modifier.size(40.dp))
        Spacer(Modifier.height(4.dp))
        Text(stringResource(R.string.agentWidgets_pairAnotherTitle), fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = c.text, textAlign = TextAlign.Center)
        Text(stringResource(R.string.agentWidgets_pairAnotherBody), fontSize = 15.sp, color = c.muted, textAlign = TextAlign.Center)
        Spacer(Modifier.height(8.dp))
        Button(onClick = onPair, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
            Text(stringResource(R.string.agentWidgets_pairAnotherAction), fontWeight = FontWeight.SemiBold)
        }
    }
}

/** At the top of the Agent widgets page while the widgets need to sync again. */
@Composable
private fun ResyncCard() {
    val c = colors
    Row(
        Modifier.fillMaxWidth().card(c).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(painterResource(R.drawable.aw_icon_sync), contentDescription = null, tint = c.attention, modifier = Modifier.size(28.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(stringResource(R.string.agentWidgets_resyncTitle), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
            Text(stringResource(R.string.agentWidgets_resyncBody), fontSize = 14.sp, color = c.muted)
        }
    }
}

/** One widget in a list: its face, title, where it came from and when it changed. */
@Composable
fun AgentWidgetListRow(w: HeldAgentWidget, desktops: List<PairedDesktop>, kvValue: (String?) -> JsonElement?, onClick: () -> Unit) {
    val c = colors
    Row(
        Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick).padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        AgentWidgetThumbnail(w, w.dataNow(kvValue))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(w.title, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = c.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            agentWidgetSource(w.meta, desktops)?.let { Text(it, fontSize = 13.sp, color = c.muted, maxLines = 1, overflow = TextOverflow.Ellipsis) }
            w.meta?.updatedAt?.let { ms ->
                val ago = DateUtils.getRelativeTimeSpanString(ms, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString()
                Text(stringResource(R.string.agentWidgets_updated, ago), fontSize = 13.sp, color = c.muted)
            }
        }
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, contentDescription = null, tint = c.muted)
    }
}

/** A widget's own page: its faces, where it came from, and Remove. */
@Composable
fun AgentWidgetPage(
    widget: HeldAgentWidget?,
    desktops: List<PairedDesktop>,
    kvValue: (String?) -> JsonElement?,
    onBack: () -> Unit,
    onRemove: (String) -> Unit,
) {
    val c = colors
    val context = LocalContext.current
    var asking by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        Header(widget?.title ?: "", onBack)
        if (widget == null) {
            Text(stringResource(R.string.agentWidgets_gone), fontSize = 15.sp, color = c.muted, modifier = Modifier.padding(16.dp))
            return@Column
        }
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(vertical = 16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                val data = widget.dataNow(kvValue)
                for (s in widget.sizes) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        AgentWidgetPreview(widget.parse, data, s)
                        Text(
                            stringResource(if (s == AgentWidgetSize.Medium) R.string.agentWidgets_size_medium else R.string.agentWidgets_size_small),
                            fontSize = 12.sp,
                            color = c.muted,
                        )
                    }
                }
            }
            val computer = widget.meta?.by?.let { by -> desktops.firstOrNull { it.deviceId == by }?.deviceName }
            val rows = listOfNotNull(
                computer?.let { stringResource(R.string.agentWidgets_from) to it },
                widget.meta?.agent?.let { stringResource(R.string.agentWidgets_agent) to it },
                widget.meta?.updatedAt?.let { ms ->
                    stringResource(R.string.agentWidgets_updatedAt) to
                        DateUtils.getRelativeDateTimeString(context, ms, DateUtils.DAY_IN_MILLIS, DateUtils.WEEK_IN_MILLIS, 0).toString()
                },
            )
            if (rows.isNotEmpty()) {
                Column(Modifier.padding(horizontal = 16.dp).fillMaxWidth().card(c)) {
                    rows.forEachIndexed { i, (label, value) ->
                        if (i > 0) HorizontalDivider(color = c.border, modifier = Modifier.padding(start = 14.dp))
                        Row(Modifier.fillMaxWidth().padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(label, fontSize = 16.sp, color = c.text)
                            Spacer(Modifier.width(16.dp).weight(1f))
                            Text(value, fontSize = 15.sp, color = c.muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
            Column(Modifier.padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    stringResource(R.string.agentWidgets_remove),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = c.danger,
                    modifier = Modifier.fillMaxWidth().card(c).clickable(role = Role.Button) { asking = true }.padding(14.dp),
                )
                Text(stringResource(R.string.agentWidgets_removeNote), fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(horizontal = 4.dp))
            }
        }
    }
    if (asking && widget != null) {
        AlertDialog(
            onDismissRequest = { asking = false },
            containerColor = c.card,
            title = { Text(stringResource(R.string.agentWidgets_removeTitle, widget.title), color = c.text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold) },
            text = { Text(stringResource(R.string.agentWidgets_removeMessage), color = c.muted, fontSize = 15.sp) },
            confirmButton = {
                TextButton(onClick = {
                    asking = false
                    onRemove(widget.id)
                }) { Text(stringResource(R.string.agentWidgets_removeConfirm), color = c.danger, fontWeight = FontWeight.SemiBold) }
            },
            dismissButton = {
                TextButton(onClick = { asking = false }) { Text(stringResource(R.string.pairing_cancel), color = c.accent) }
            },
        )
    }
}
