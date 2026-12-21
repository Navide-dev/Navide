package dev.navide.mobile.ui

import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import dev.navide.mobile.NavideViewModel
import dev.navide.mobile.Phase
import dev.navide.mobile.R
import dev.navide.mobile.model.paneKey
import dev.navide.mobile.widgets.paneKeyOfRoute
import dev.navide.mobile.model.repliesFor
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.settings.waitingCards
import kotlinx.coroutines.delay

private enum class Tab(val label: Int, val icon: ImageVector) {
    Panes(R.string.tabs_panes, Icons.AutoMirrored.Filled.List),
    Notifications(R.string.tabs_notifications, Icons.Filled.Notifications),
    Settings(R.string.tabs_settings, Icons.Filled.Settings),
}

private const val BANNER_MS = 5_000L

@Composable
fun AppRoot(vm: NavideViewModel) {
    val c = colors
    when (vm.phase) {
        Phase.Loading -> Box(Modifier.fillMaxSize().background(c.bg), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = c.accent)
        }
        Phase.Unpaired -> Box(Modifier.fillMaxSize().background(c.bg).systemBarsPadding()) {
            Unpaired(vm)
        }
        Phase.Paired -> Paired(vm)
    }
}

/** The pairing screen, with Navide Cloud's sign-in or account and their pages over it. */
@Composable
private fun Unpaired(vm: NavideViewModel) {
    val c = colors
    var cloudPage by rememberSaveable { mutableStateOf<CloudPage?>(null) }
    var askSignOut by rememberSaveable { mutableStateOf(false) }
    BackHandler(enabled = cloudPage != null) { cloudPage = if (cloudPage == CloudPage.Delete) CloudPage.Account else null }

    val signedIn = vm.cloud != null
    var wasSignedIn by rememberSaveable { mutableStateOf(signedIn) }
    LaunchedEffect(signedIn) {
        if (signedIn != wasSignedIn) {
            cloudPage = pairingCloudPageAfter(cloudPage, signedIn)
            wasSignedIn = signedIn
        }
    }

    val openCloud = { cloudPage = if (signedIn) CloudPage.Account else CloudPage.SignIn }
    when (cloudPage) {
        CloudPage.SignIn -> CloudSignInPage(vm.cloudBusy, vm::cloudSignIn) { cloudPage = null }
        CloudPage.Account -> CloudAccountPage(
            vm.cloud,
            vm.cloudBusy,
            askFirst = askSignOut,
            onSignOut = {
                askSignOut = false
                vm.cloudSignOut()
            },
            onDelete = {
                askSignOut = false
                cloudPage = CloudPage.Delete
            },
            onBack = {
                askSignOut = false
                cloudPage = null
            },
        )
        CloudPage.Delete -> CloudDeletePage(vm.cloudBusy, vm::cloudDelete) { cloudPage = CloudPage.Account }
        null -> PairingScreen(vm, if (vm.revoked) stringResource(R.string.settings_revoked) else null) {
            when (pairingCloudEntry(vm.cloud)) {
                PairingCloudEntry.SignInButton ->
                    NavButton(stringResource(R.string.cloud_signIn_title), openCloud, quiet = true, modifier = Modifier.card(c))
                PairingCloudEntry.AccountRow ->
                    Column(Modifier.fillMaxWidth().card(c)) { CloudRow(vm.cloud, divider = false, onClick = openCloud) }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Paired(vm: NavideViewModel) {
    val c = colors
    var tab by rememberSaveable { mutableStateOf(Tab.Panes) }
    /** The pane open in the panes tab, by paneKey. */
    var openPane by rememberSaveable { mutableStateOf<String?>(null) }
    val latest = vm.latest

    /** Where the settings tab has gone: null for Settings, "" for the agent widgets, else one widget's id. */
    var widgetPage by rememberSaveable { mutableStateOf<String?>(null) }

    /** A subpage of Settings → This phone that is open. */
    var localPage by rememberSaveable { mutableStateOf<LocalPage?>(null) }

    /** A Navide Cloud page that is open, over Settings or the agent widgets. */
    var cloudPage by rememberSaveable { mutableStateOf<CloudPage?>(null) }
    var askSignOut by rememberSaveable { mutableStateOf(false) }

    BackHandler(enabled = openPane != null) { openPane = null }
    BackHandler(enabled = tab == Tab.Settings && localPage != null) { localPage = null }
    BackHandler(enabled = tab == Tab.Settings && widgetPage != null) { widgetPage = if (widgetPage == "") null else "" }
    BackHandler(enabled = tab == Tab.Settings && cloudPage != null) { cloudPage = if (cloudPage == CloudPage.Delete) CloudPage.Account else null }
    BackHandler(enabled = tab == Tab.Settings && vm.pairingAnother) { vm.closePairAnother() }

    // Just paired: ask to allow notifications (Android 13 and later); the answer blocks nothing.
    val askNotifications = rememberAskNotifications()
    LaunchedEffect(vm.askNotifications) {
        if (vm.askNotifications) {
            vm.notificationsAsked()
            askNotifications()
        }
    }

    // Pair another computer opens over Settings, also from a navide://pair link on another tab.
    LaunchedEffect(vm.pairingAnother) { if (vm.pairingAnother) tab = Tab.Settings }

    // Signed in: the sign-in page closes. Signed out or deleted: the account's pages close.
    val signedIn = vm.cloud != null
    var wasSignedIn by rememberSaveable { mutableStateOf(signedIn) }
    LaunchedEffect(signedIn) {
        if (signedIn != wasSignedIn) {
            if (signedIn && cloudPage == CloudPage.SignIn) cloudPage = null
            if (!signedIn && cloudPage != CloudPage.SignIn) cloudPage = null
            wasSignedIn = signedIn
        }
    }

    // Debug builds, for screenshots: open a Navide Cloud page.
    LaunchedEffect(Unit) {
        val screen = vm.debugCloudScreen ?: return@LaunchedEffect
        vm.debugCloudScreen = null
        tab = Tab.Settings
        when (screen) {
            "signin" -> cloudPage = CloudPage.SignIn
            "account" -> cloudPage = CloudPage.Account
            "signout" -> {
                askSignOut = true
                cloudPage = CloudPage.Account
            }
            "delete" -> cloudPage = CloudPage.Delete
            "widgets" -> widgetPage = ""
        }
    }

    // A widget was tapped: open its pane, the panes, the notifications, or its own page.
    val route = vm.openRoute
    LaunchedEffect(route) {
        val uri = route?.let(Uri::parse) ?: return@LaunchedEffect
        when (uri.host) {
            "widget" -> {
                tab = Tab.Settings
                widgetPage = uri.pathSegments.firstOrNull()
            }
            "widgets" -> {
                tab = Tab.Settings
                widgetPage = ""
            }
            "notifications" -> tab = Tab.Notifications
            // The home-screen notice for a widget from a computer not paired yet.
            "pair-another" -> vm.pairAnotherComputer()
            "pane" -> {
                tab = Tab.Panes
                openPane = paneKeyOfRoute(route)
            }
            else -> {
                tab = Tab.Panes
                openPane = null
            }
        }
        vm.routeOpened()
    }
    LaunchedEffect(tab, widgetPage) { if (tab == Tab.Settings) vm.reloadAgentWidgets() }

    val locale = LocalConfiguration.current.locales[0]
    LaunchedEffect(locale) { vm.localeChanged(locale) }

    // Cards past their time go on every tab, so the Settings count stays true.
    val hasCards = vm.settings.cards.isNotEmpty()
    LaunchedEffect(hasCards) {
        while (hasCards) {
            delay(1_000)
            vm.expireCards()
        }
    }
    val waitingCards = vm.settings.waitingCards(System.currentTimeMillis())

    LaunchedEffect(latest) {
        if (latest != null) {
            delay(BANNER_MS)
            vm.dismissLatest()
        }
    }

    val open = openPane?.let { key ->
        vm.roster.firstNotNullOfOrNull { d -> d.panes.firstOrNull { paneKey(d.deviceId, it) == key }?.let { d to it } }
    }

    val banner: (@Composable () -> Unit)? = latest?.takeIf { tab != Tab.Notifications }?.let { event ->
        {
            EventBanner(event) {
                vm.dismissLatest()
                if (event.kind == PaneEventKind.Done) {
                    tab = Tab.Notifications
                } else {
                    openPane = event.paneKey
                    tab = Tab.Panes
                }
            }
        }
    }
    val paneOpen = tab == Tab.Panes && openPane != null

    Column(Modifier.fillMaxSize().background(c.bg).imePadding()) {
        Box(Modifier.weight(1f).fillMaxWidth().statusBarsPadding()) {
            when {
                tab == Tab.Panes && openPane == null ->
                    PanesScreen(vm.roster, vm.connection, vm.statusLabels, vm.tooOld) { openPane = it }
                tab == Tab.Panes -> {
                    val desk = open?.first
                    val pane = open?.second
                    PaneScreen(
                        pane = pane,
                        deviceName = desk?.deviceName ?: "",
                        connection = vm.connection,
                        labels = vm.statusLabels,
                        sent = vm.sent.filter { it.paneKey == openPane },
                        replies = if (desk != null && pane != null) repliesFor(vm.replies, desk.deviceId, pane.workspace, pane.name) else emptyList(),
                        prompts = if (desk != null && pane != null) {
                            vm.prompts.filter { it.deviceId == desk.deviceId && it.workspace == pane.workspace && it.paneName == pane.name }
                        } else {
                            emptyList()
                        },
                        answers = vm.answers,
                        onSend = { text, mode -> if (desk != null && pane != null) vm.send(desk.deviceId, pane, text, mode) },
                        onAnswer = vm::answer,
                        onBack = { openPane = null },
                        banner = banner,
                        tooOld = desk != null && desk.deviceId in vm.tooOld,
                    )
                }
                tab == Tab.Notifications -> NotificationsScreen(vm.events, rememberPushUsable()) {
                    openPane = it
                    tab = Tab.Panes
                }
                vm.pairingAnother -> PairingScreen(vm, null, another = true, onClose = vm::closePairAnother)
                cloudPage == CloudPage.SignIn -> CloudSignInPage(vm.cloudBusy, vm::cloudSignIn) { cloudPage = null }
                cloudPage == CloudPage.Account -> CloudAccountPage(
                    vm.cloud,
                    vm.cloudBusy,
                    askFirst = askSignOut,
                    onSignOut = {
                        askSignOut = false
                        vm.cloudSignOut()
                    },
                    onDelete = {
                        askSignOut = false
                        cloudPage = CloudPage.Delete
                    },
                    onBack = {
                        askSignOut = false
                        cloudPage = null
                    },
                )
                cloudPage == CloudPage.Delete -> CloudDeletePage(vm.cloudBusy, vm::cloudDelete) { cloudPage = CloudPage.Account }
                localPage == LocalPage.NotificationKinds -> NotificationKindsPage(vm.localPrefs, vm::updateLocalPrefs) { localPage = null }
                localPage == LocalPage.ReadAloud -> ReadAloudPage(vm) { localPage = null }
                widgetPage == "" -> AgentWidgetsList(
                    signedIn,
                    { cloudPage = CloudPage.SignIn },
                    vm.agentWidgets,
                    vm.pairedComputers,
                    vm.agentWidgetStore::kvValue,
                    onBack = { widgetPage = null },
                    onOpen = { widgetPage = it },
                    needsResync = vm.agentWidgetsNeedResync,
                    needsAnotherComputer = vm.agentWidgetsNeedAnotherComputer,
                    onPairAnotherComputer = vm::pairAnotherComputer,
                    sync = vm.agentWidgetsSync,
                    email = vm.cloud?.email,
                    unknownComputers = vm.agentWidgetsUnknownComputers,
                )
                widgetPage != null -> AgentWidgetPage(
                    vm.agentWidgets.firstOrNull { it.id == widgetPage },
                    vm.pairedComputers,
                    vm.agentWidgetStore::kvValue,
                    onBack = { widgetPage = "" },
                    onRemove = {
                        vm.removeAgentWidget(it)
                        widgetPage = ""
                    },
                )
                else -> SettingsScreen(
                    vm.pairedComputers,
                    vm.demo.takeUnless { vm.debugHideDemo },
                    vm.appearance,
                    vm::chooseAppearance,
                    vm::unpair,
                    vm::pairAnotherComputer,
                    vm::unpairComputer,
                    vm.removedComputers,
                    vm.e2eOld,
                    vm.e2eKeyChanged,
                    vm.e2eUnreadable,
                    vm.e2eRebuilt,
                    vm::dismissE2eRebuilt,
                    vm.unpairNotSaved,
                    vm.unpairNotSavedFor,
                    cloudRow = { CloudRow(vm.cloud) { cloudPage = if (signedIn) CloudPage.Account else CloudPage.SignIn } },
                    phoneRows = { LocalSettingsRows(vm) { localPage = it } },
                    agentWidgets = { AgentWidgetsRow(vm.agentWidgets.size, signedIn) { widgetPage = "" } },
                ) { ComputerSettingsList(vm) }
            }
            if (banner != null && !paneOpen) Box(Modifier.align(Alignment.TopCenter)) { banner() }
        }
        // The tab bar steps aside while the keyboard is up, so the composer stays above it.
        if (!WindowInsets.isImeVisible) {
            HorizontalDivider(color = c.border)
            NavigationBar(containerColor = c.card) {
                for (t in Tab.entries) {
                    val selected = tab == t
                    NavigationBarItem(
                        selected = selected,
                        onClick = { tab = t },
                        icon = {
                            val count = when (t) {
                                Tab.Notifications -> vm.events.size
                                Tab.Settings -> waitingCards
                                Tab.Panes -> 0
                            }
                            if (count > 0) {
                                BadgedBox(badge = { Badge(containerColor = c.accent) { Text(count.toString()) } }) {
                                    Icon(t.icon, contentDescription = null)
                                }
                            } else {
                                Icon(t.icon, contentDescription = null)
                            }
                        },
                        label = { Text(stringResource(t.label), fontWeight = FontWeight.SemiBold) },
                        colors = NavigationBarItemDefaults.colors(
                            selectedIconColor = c.accent,
                            selectedTextColor = c.accent,
                            unselectedIconColor = c.muted,
                            unselectedTextColor = c.muted,
                            indicatorColor = c.bg,
                        ),
                    )
                }
            }
        }
    }
}
