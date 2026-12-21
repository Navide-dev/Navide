package dev.navide.mobile.push

import android.content.Context
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.pairedDesktops
import dev.navide.mobile.model.DesktopRoster
import java.io.File
import kotlinx.serialization.json.Json

/** Where the panes for naming a push are kept: the app's private files, not backed up or transferred. */
fun pushRosterStore(context: Context) = PushRosterStore(File(context.filesDir, PushRosterStore.FILE))

/**
 * The panes of the paired computers as their last roster listed them, only
 * deviceId, workspace and pane name, so a push can be named while the app is
 * not running. Each computer's list is replaced by its next roster.
 */
class PushRosterStore(private val file: File) {
    private val json = Json { ignoreUnknownKeys = true }

    @Synchronized
    fun load(): List<PushTarget> =
        runCatching { json.decodeFromString<List<PushTarget>>(file.readText(Charsets.UTF_8)) }.getOrDefault(emptyList())

    /** A roster arrived: its computers' lists are replaced, those no longer paired go. */
    @Synchronized
    fun synced(credentials: List<Credential>, roster: List<DesktopRoster>) = save(syncedTargets(load(), credentials, roster))

    /** After unpairing: only the computers of [credentials] stay. */
    @Synchronized
    fun keepOnly(credentials: List<Credential>) = save(syncedTargets(load(), credentials, emptyList()))

    @Synchronized
    fun clear() {
        file.delete()
    }

    private fun save(targets: List<PushTarget>) {
        if (targets == load()) return
        if (targets.isEmpty()) return clear()
        // Written beside the file and moved over it, so a reader never sees half a file.
        runCatching {
            file.parentFile?.mkdirs()
            val tmp = File(file.parentFile, file.name + ".tmp")
            tmp.writeText(json.encodeToString(targets), Charsets.UTF_8)
            tmp.renameTo(file) || run {
                file.delete()
                tmp.renameTo(file)
            }
        }
    }

    companion object {
        const val FILE = "push-roster.json"
    }
}

/** [old] with each computer in [roster] replaced by its panes, and computers not in [credentials] dropped. */
fun syncedTargets(old: List<PushTarget>, credentials: List<Credential>, roster: List<DesktopRoster>): List<PushTarget> {
    val paired = pairedDesktops(credentials).map { it.deviceId }.toSet()
    val fresh = roster.filter { it.deviceId in paired }
    val replaced = fresh.map { it.deviceId }.toSet()
    return old.filter { it.deviceId in paired && it.deviceId !in replaced } +
        fresh.flatMap { d -> d.panes.map { PushTarget(d.deviceId, it.workspace, it.name) } }
}
