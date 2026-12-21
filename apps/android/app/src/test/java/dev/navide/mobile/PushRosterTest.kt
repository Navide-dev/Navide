package dev.navide.mobile

import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.push.PushMessage
import dev.navide.mobile.push.PushRosterStore
import dev.navide.mobile.push.PushTarget
import dev.navide.mobile.push.pushNotice
import dev.navide.mobile.push.pushRef
import dev.navide.mobile.push.pushRefs
import dev.navide.mobile.widgets.paneKeyOfRoute
import java.io.File
import java.nio.file.Files
import javax.xml.parsers.DocumentBuilderFactory
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.w3c.dom.Element

class PushRosterTest {
    private val dir: File = Files.createTempDirectory("push-roster").toFile()
    private val file = File(dir, PushRosterStore.FILE)

    // Fake tokens, built at runtime.
    private fun credential(n: Int, deviceId: String) = Credential("phone-$n", "nvm_" + "roster-test_" + n, listOf(PairedDesktop(deviceId, "Computer $n", "sk")))
    private val a = credential(1, "dev-a")
    private val b = credential(2, "dev-b")

    private fun pane(name: String, workspace: String = "ws") = PaneSummary(name, "claude", "idle", null, workspace)

    @Test
    fun aPushIsNamedAfterTheProcessIsGone() {
        PushRosterStore(file).synced(listOf(a, b), listOf(DesktopRoster("dev-a", "A", listOf(pane("lead"))), DesktopRoster("dev-b", "B", listOf(pane("build")))))
        // A new process: nothing in memory, only what was stored.
        val stored = PushRosterStore(file).load()
        val n = pushNotice(mapOf("kind" to "completed", "ref" to pushRef(a.token, "dev-a", "ws", "lead"))) { pushRefs(listOf(a, b), stored) }!!
        assertEquals(PushMessage.Pane(PaneEventKind.Done, "lead", "ws"), n.message)
        assertEquals("dev-a\u0000ws\u0000lead", paneKeyOfRoute(n.route!!))
    }

    @Test
    fun onlyDeviceIdWorkspaceAndPaneNameAreStored() {
        PushRosterStore(file).synced(listOf(a), listOf(DesktopRoster("dev-a", "Secret Computer Name", listOf(pane("lead")), "9.9.9", 7)))
        val text = file.readText()
        assertEquals("""[{"deviceId":"dev-a","workspace":"ws","paneName":"lead"}]""", text)
        assertFalse(text.contains(a.token))
    }

    @Test
    fun eachSyncReplacesThatComputersList() {
        val store = PushRosterStore(file)
        store.synced(listOf(a, b), listOf(DesktopRoster("dev-a", "A", listOf(pane("lead"), pane("closing"))), DesktopRoster("dev-b", "B", listOf(pane("build")))))
        // Only computer A's roster this time: its closed pane goes, B's list stays.
        store.synced(listOf(a, b), listOf(DesktopRoster("dev-a", "A", listOf(pane("lead")))))
        assertEquals(listOf(PushTarget("dev-b", "ws", "build"), PushTarget("dev-a", "ws", "lead")), PushRosterStore(file).load())
        store.synced(listOf(a, b), listOf(DesktopRoster("dev-a", "A", emptyList())))
        assertEquals(listOf(PushTarget("dev-b", "ws", "build")), store.load())
    }

    @Test
    fun unpairingRemovesThatPairingsPanes() {
        val store = PushRosterStore(file)
        store.synced(listOf(a, b), listOf(DesktopRoster("dev-a", "A", listOf(pane("lead"))), DesktopRoster("dev-b", "B", listOf(pane("build")))))
        store.keepOnly(listOf(b))
        assertEquals(listOf(PushTarget("dev-b", "ws", "build")), PushRosterStore(file).load())
        // A roster still naming the unpaired computer is not kept for it.
        store.synced(listOf(b), listOf(DesktopRoster("dev-a", "A", listOf(pane("lead")))))
        assertEquals(listOf(PushTarget("dev-b", "ws", "build")), store.load())
        store.clear()
        assertFalse(file.exists())
        assertEquals(emptyList<PushTarget>(), PushRosterStore(file).load())
    }

    @Test
    fun theStoredPanesAndWidgetsAreNeitherBackedUpNorTransferred() {
        val main = listOf(File("src/main"), File("app/src/main")).first { it.isDirectory }
        val manifest = parse(File(main, "AndroidManifest.xml")).getElementsByTagName("application").item(0) as Element
        assertEquals("false", manifest.getAttribute("android:allowBackup"))
        // Below Android 12: no backup at all.
        assertEquals("false", manifest.getAttribute("android:fullBackupContent"))
        assertEquals("@xml/data_extraction_rules", manifest.getAttribute("android:dataExtractionRules"))
        val rules = parse(File(main, "res/xml/data_extraction_rules.xml"))
        for (section in listOf("cloud-backup", "device-transfer")) {
            val s = rules.getElementsByTagName(section).item(0) as Element
            val excludes = s.getElementsByTagName("exclude")
            val whole = (0 until excludes.length).map { excludes.item(it) as Element }.filter { !it.hasAttribute("path") }.map { it.getAttribute("domain") }
            // The push panes and the widgets are in the app's own files (domain "file"); nothing is included.
            assertTrue(section, "file" in whole)
            assertTrue(section, "root" in whole)
            assertEquals(section, 0, s.getElementsByTagName("include").length)
        }
    }

    private fun parse(f: File) = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(f)
}
