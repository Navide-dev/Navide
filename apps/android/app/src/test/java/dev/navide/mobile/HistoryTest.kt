package dev.navide.mobile

import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.dispatchStatusFrame
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.replyAckFrame
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.addReply
import dev.navide.mobile.model.capPerPane
import dev.navide.mobile.model.receiveReply
import dev.navide.mobile.model.str
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class HistoryTest {
    private fun sent(key: String, pane: String, state: DispatchState = DispatchState.Delivered) =
        SentMessage(key, "d\u0000w\u0000$pane", "text $key", DispatchMode.Queue, state, at = 1)

    private fun reply(id: String, pane: String) = PaneReply(id, "d", "w", pane, "", "hi $id", 1)

    @Test
    fun eachPaneKeepsItsNewest100() {
        val newestFirst = (150 downTo 1).map { sent("a$it", "a") } + (1..3).map { sent("b$it", "b") }
        val kept = capPerPane(newestFirst, 100) { it.paneKey }
        assertEquals(100, kept.count { it.paneKey.endsWith("a") })
        assertEquals("a150", kept.first().msgKey)
        assertEquals("a51", kept.filter { it.paneKey.endsWith("a") }.last().msgKey)
        assertEquals(3, kept.count { it.paneKey.endsWith("b") })

        // Replies of a quiet pane are not pushed out by a busy one.
        var replies = addReply(emptyList(), reply("quiet", "q"))
        for (i in 1..120) replies = addReply(replies, reply("r$i", "busy"))
        assertEquals(101, replies.size)
        assertEquals("quiet", replies.last().replyId)
    }

    @Test
    fun restoresSentAndRepliesAsSaved() {
        val saved = History(
            sent = listOf(
                sent("s2", "a", DispatchState.Pending),
                sent("s1", "a", DispatchState.Queued),
                sent("s0", "a", DispatchState.Failed).copy(reason = "busy"),
            ),
            replies = listOf(reply("r1", "a")),
        )
        assertEquals(saved, decodeHistory(encodeHistory(saved)))
        assertEquals(History(), decodeHistory(null))
        assertEquals(History(), decodeHistory("not json"))
    }

    @Test
    fun asksEachComputerAboutMessagesStillSendingInBatchesOf50() {
        val pending = (1..60).map { sent("a$it", "a", DispatchState.Pending) } +
            SentMessage("x1", "other\u0000w\u0000p", "t", DispatchMode.Queue, DispatchState.Pending, at = 1) +
            sent("done", "a")
        val requests = statusRequests(pending)
        assertEquals(listOf("d" to 50, "d" to 10, "other" to 1), requests.map { it.first to it.second.size })
        assertTrue(requests.none { "done" in it.second })
        val frame = parseFrame(dispatchStatusFrame("q1", "other", listOf("x1")))!!
        assertEquals("mobile.dispatch.status", frame["type"].str())
        assertEquals("q1", frame["reqId"].str())
    }

    @Test
    fun statusesShowWhatTheComputerReported() {
        val f = parseFrame(
            """{"type":"mobile.dispatch.statuses","reqId":"q1","deviceId":"d","items":[
                {"msgKey":"s1","state":"delivered"},{"msgKey":"s2","state":"queued"},
                {"msgKey":"s3","state":"failed","reason":"busy"},{"msgKey":"s4","state":"rejected","reason":"stale"},
                {"msgKey":"s5","state":"unknown"},{"msgKey":"s6","state":"pending"},{"state":"delivered"}]}""",
        )!!
        val event = sessionEvent(f) as TransportEvent.DispatchStatuses
        assertEquals("q1", event.reqId)
        val before = (1..7).map { sent("s$it", "a", DispatchState.Pending) }
        val after = applyStatuses(before, event.items)
        assertEquals(
            listOf(
                DispatchState.Delivered, DispatchState.Queued, DispatchState.Failed, DispatchState.Rejected,
                DispatchState.Unknown, DispatchState.Pending, DispatchState.Pending,
            ),
            after.map { it.state },
        )
        assertEquals(listOf(null, null, "busy", "stale", null, null, null), after.map { it.reason })

        // An error for the request: desktop_offline means not sure; the error names the reqId only.
        assertEquals(
            TransportEvent.RequestError("q1", "desktop_offline"),
            sessionEvent(parseFrame("""{"type":"error","code":"desktop_offline","reqId":"q1"}""")!!),
        )
        val unsure = markUnknown(listOf(sent("s1", "a", DispatchState.Pending), sent("s2", "a")), listOf("s1", "s2"))
        assertEquals(listOf(DispatchState.Unknown, DispatchState.Delivered), unsure.map { it.state })
        // A live result never reports "unknown".
        assertNull(sessionEvent(parseFrame("""{"type":"mobile.dispatch.result","msgKey":"s1","state":"unknown"}""")!!))
    }

    @Test
    fun aDuplicateReplyIsKeptOnceButAckedEachTime() {
        val acks = mutableListOf<String>()
        var list = receiveReply(emptyList(), reply("r1", "a")) { acks += it }
        list = receiveReply(list, reply("r1", "a")) { acks += it }
        assertEquals(listOf("r1"), list.map { it.replyId })
        assertEquals(listOf("r1", "r1"), acks)
        assertEquals("""{"type":"mobile.reply.ack","replyId":"r1"}""", replyAckFrame("r1"))
    }
}
