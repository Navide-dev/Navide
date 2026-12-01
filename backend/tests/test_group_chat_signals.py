"""group_chat_signals: each signal the commander acts on fires on its own
simulated conversation, and a plain exchange raises none."""

from __future__ import annotations

from agent_team_backend.group_chat_signals import compute, similarity
from agent_team_backend.group_chat_store import GroupMessage

T0 = 1_000_000


def m(seq: int, sender: str, text: str, *, at: int = 0, name: str = "") -> GroupMessage:
    return GroupMessage(chat_id="c", seq=seq, kind="message", sender=sender, sender_name=name or sender, text=text,
                        created_at=T0 + (at if at else seq * 300))


def keys(msgs: list[GroupMessage], **kw: object) -> set[str]:
    opts = {"summary": "", "used": 0, "budget": 50_000, "commander_name": "lead", **kw}
    return {s.key for s in compute(msgs, **opts)}  # type: ignore[arg-type]


def test_a_plain_exchange_raises_nothing():
    assert keys([m(1, "a", "我先看一下 store 的 schema"), m(2, "b", "好，我寫前端")]) == set()


def test_who_takes_it_needs_a_decision():
    assert "decision" in keys([m(1, "user", "U2 剩下的誰接？")])
    assert "decision" in keys([m(1, "a", "方案 A：先做後端"), m(2, "b", "方案 B：先做介面")])


def test_two_repeats_in_a_row():
    msgs = [m(1, "a", "我們應該先把資料表設計好再寫 API"), m(2, "b", "我們應該先把資料表設計好再寫 API 才對"),
            m(3, "c", "我們應該先把資料表設計好，再寫 API")]
    assert "repeat" in keys(msgs)


def test_the_same_member_twice_quickly_or_a_burst_is_crosstalk():
    assert "crosstalk" in keys([m(1, "a", "一", at=10), m(2, "b", "二", at=20), m(3, "a", "三", at=40)])
    assert "crosstalk" in keys([m(1, "a", "一", at=10), m(2, "b", "二", at=20), m(3, "c", "三", at=30)])


def test_budget_at_80_percent():
    assert "budget" in keys([m(1, "a", "hi")], used=40_000)
    assert "budget" not in keys([m(1, "a", "hi")], used=39_999)


def test_drifting_away_from_the_summary():
    summary = "正在做群組頻道的派送規則與摘要"
    msgs = [m(1, "a", "晚餐吃什麼"), m(2, "b", "天氣不錯"), m(3, "c", "週末去爬山")]
    assert "drift" in keys(msgs, summary=summary)
    assert "drift" not in keys([m(1, "a", "派送規則的摘要寫好了"), *msgs[1:]], summary=summary)


def test_the_user_telling_the_commander():
    assert "instruction" in keys([m(1, "user", "現在開始收斂")])
    assert "instruction" in keys([m(1, "user", "@lead 幫忙排個順序")])
    assert "instruction" not in keys([m(1, "a", "現在開始收斂")])


def test_similarity_is_symmetric_and_bounded():
    assert similarity("abc", "abc") == 1.0 and similarity("", "x") == 0.0
    assert similarity("群組頻道", "頻道群組") == similarity("頻道群組", "群組頻道")
