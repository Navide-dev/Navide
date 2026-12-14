package dev.navide.mobile.model

const val MAX_REPLIES = 100

/** Keeps each replyId once, newest first, at most [max]. */
fun addReply(list: List<PaneReply>, reply: PaneReply, max: Int = MAX_REPLIES): List<PaneReply> =
    if (list.any { it.replyId == reply.replyId }) list else (listOf(reply) + list).take(max)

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

/** Newest first. */
fun <T> conversation(sent: List<T>, replies: List<PaneReply>, key: (T) -> String, at: (T) -> Long): List<ConversationItem> =
    (sent.map { SentItem(key(it), at(it), it) } + replies.map { ReplyItem(it) }).sortedByDescending { it.at }

/** The replies that belong to one pane. */
fun repliesFor(replies: List<PaneReply>, deviceId: String, workspace: String, paneName: String): List<PaneReply> =
    replies.filter { it.deviceId == deviceId && it.workspace == workspace && it.paneName == paneName }
