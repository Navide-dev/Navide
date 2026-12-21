package dev.navide.mobile.model

const val MAX_REPLIES = 100

/** Keeps the first [max] items of each pane; the list is newest first. */
fun <T> capPerPane(list: List<T>, max: Int, pane: (T) -> String): List<T> {
    val counts = HashMap<String, Int>()
    return list.filter { item ->
        val n = counts.getOrDefault(pane(item), 0)
        counts[pane(item)] = n + 1
        n < max
    }
}

fun replyPaneKey(reply: PaneReply): String = "${reply.deviceId}\u0000${reply.workspace}\u0000${reply.paneName}"

/** Keeps each replyId once, newest first, at most [max] per pane. */
fun addReply(list: List<PaneReply>, reply: PaneReply, max: Int = MAX_REPLIES): List<PaneReply> =
    if (list.any { it.replyId == reply.replyId }) list else capPerPane(listOf(reply) + list, max, ::replyPaneKey)

/**
 * Adds a reply and always acknowledges it, also when it is a copy already kept:
 * the relay resends a reply until the phone acknowledges it.
 */
fun receiveReply(list: List<PaneReply>, reply: PaneReply, ack: (String) -> Unit): List<PaneReply> =
    addReply(list, reply).also { ack(reply.replyId) }

/** One line of a pane's conversation: something this phone sent, or the pane's reply. */
sealed interface ConversationItem {
    val key: String
    val at: Long
}

data class SentItem<T>(override val key: String, override val at: Long, val message: T) : ConversationItem
data class ReplyItem(val reply: PaneReply) : ConversationItem {
    override val key: String get() = "reply:${reply.replyId}"
    override val at: Long get() = reply.at
}

/**
 * Newest first. A reply never sorts before the message it answers: its time is
 * the computer's clock and the message's is this phone's, so a quick reply can
 * otherwise read as older than its question when the two clocks differ.
 */
fun <T> conversation(sent: List<T>, replies: List<PaneReply>, key: (T) -> String, at: (T) -> Long): List<ConversationItem> {
    val sentAt = sent.associate { key(it) to at(it) }
    fun order(item: ConversationItem): Long =
        if (item is ReplyItem) maxOf(item.at, (sentAt[item.reply.inReplyTo] ?: Long.MIN_VALUE) + 1) else item.at
    return (sent.map { SentItem(key(it), at(it), it) } + replies.map { ReplyItem(it) }).sortedByDescending(::order)
}

/** The replies that belong to one pane. */
fun repliesFor(replies: List<PaneReply>, deviceId: String, workspace: String, paneName: String): List<PaneReply> =
    replies.filter { it.deviceId == deviceId && it.workspace == workspace && it.paneName == paneName }
