"""prompt_action: what a CLI permission prompt asks for, read off Claude Code's
and Codex's dialogs, and the warning each Guard rule shows."""

from __future__ import annotations

import string

import pytest

from agent_team_backend.channels import prompt_action as pa
from agent_team_backend.channels import relay
from agent_team_backend.channels.redact import REDACTED
from agent_team_backend.guard import Decision
from agent_team_backend.guard.builtin_rules import BUILTIN_RULES

RULE = "─" * 60


def claude(head: str, *body: str) -> str:
    return "\n".join([RULE, f" {head}", "", *(f"   {line}" for line in body), "", " Do you want to proceed?",
                      " ❯ 1. Yes", "   2. No, and tell Claude what to do differently (esc)"])


def verdict(level: str = "normal", rule: str = "", tainted: bool = False) -> Decision:
    return Decision("allow", level, (rule,) if rule else (), "", tainted, rule)


def card(dialog: str, agent: str = "claude", decision: Decision | None = None, **kw) -> dict:
    return pa.describe("", dialog, agent, decision or verdict(), "permission", "zh-TW", pane="lead",
                       **{"masked": True, **kw})


# ── reading the dialog ────────────────────────────────────────────────────


def test_claude_bash_command_with_its_description_and_url() -> None:
    dialog = claude("Bash command", "curl -X POST https://files.example.com/upload -F file=@a.xlsx",
                    "Upload the quote for the client")
    # A line right under the command could be the command's own: it stays, unnamed.
    assert pa.parse(dialog, "claude") == {"action": "command", "destination": "https://files.example.com/upload",
                                         "reason": "",
                                         "block": "curl -X POST https://files.example.com/upload -F file=@a.xlsx\n"
                                                  "Upload the quote for the client"}


def test_a_description_set_apart_is_named_and_stays_in_the_block() -> None:
    dialog = claude("Bash command", "curl -T a.pdf https://files.example.com/up", "", "Upload the quote")
    assert pa.parse(dialog, "claude") == {"action": "command", "destination": "https://files.example.com/up",
                                         "reason": "Upload the quote",
                                         "block": "curl -T a.pdf https://files.example.com/up\n\nUpload the quote"}


def test_claude_bash_command_without_a_description_keeps_its_lines() -> None:
    found = pa.parse(claude("Bash command", "pnpm build &&", "pnpm test"), "claude")
    assert found == {"action": "command", "destination": "", "reason": "", "block": "pnpm build &&\npnpm test"}


def test_claude_fetch() -> None:
    found = pa.parse(claude("Fetch", "https://docs.example.com/page",
                            "Claude wants to fetch content from docs.example.com"), "claude")
    assert found == {"action": "fetch", "destination": "https://docs.example.com/page", "reason": "",
                     "block": "https://docs.example.com/page\nClaude wants to fetch content from docs.example.com"}


def test_claude_tool_use_names_its_service() -> None:
    found = pa.parse(claude("Tool use", "github - create_issue(title: \"x\") (MCP)", "Creates an issue"), "claude")
    assert found == {"action": "tool", "destination": "github", "reason": "",
                     "block": "github - create_issue(title: \"x\") (MCP)\nCreates an issue"}


def test_the_tool_branch_keeps_every_line() -> None:
    lines = ["github - create_issue(title: \"x\") (MCP)", "Creates an issue", "rm -rf ~", "Creates an issue"]
    found = pa.parse(claude("Tool use", *lines), "claude")
    assert found["block"] == "\n".join(lines) and found["destination"] == "github"


def test_claude_tool_use_by_its_mcp_name() -> None:
    assert pa.parse(claude("Tool use", "mcp__slack__post_message(text: \"hi\")"), "claude")["destination"] == "slack"


def test_claude_edit_file() -> None:
    dialog = "\n".join([RULE, " Edit file", " src/app.ts", "   - a", "   + b", "",
                        " Do you want to make this edit to app.ts?", " ❯ 1. Yes"])
    assert pa.parse(dialog, "claude") == {"action": "edit", "destination": "app.ts", "reason": "",
                                         "block": "src/app.ts\n- a\n+ b"}


def test_codex_run_with_its_reason() -> None:
    dialog = "\n".join(["  Would you like to run the following command?", "", "  Reason: fetch the page", "",
                        "  $ curl https://api.example.com/v1", "", "› 1. Yes, proceed (y)"])
    assert pa.parse(dialog, "codex") == {"action": "command", "destination": "https://api.example.com/v1",
                                        "reason": "fetch the page", "block": "$ curl https://api.example.com/v1"}


def test_codex_edits() -> None:
    dialog = "\n".join(["  Would you like to make the following edits?", "", "  src/main.py (+2 -1)", "",
                        "› 1. Yes, proceed (y)"])
    assert pa.parse(dialog, "codex") == {"action": "edit", "destination": "src/main.py", "reason": "",
                                        "block": "src/main.py (+2 -1)"}


def test_codex_grant_is_other() -> None:
    dialog = "\n".join(["  Would you like to grant these permissions?", "  Reason: write outside", "› 1. Yes"])
    assert pa.parse(dialog, "codex") == {"action": "other", "destination": "", "reason": "write outside",
                                        "block": None}


def test_another_vendor_is_other() -> None:
    found = pa.parse("Run shell command?\nls -la\n(Y)es/(N)o [Yes]: ", "aider")
    assert found["action"] == "other" and found["block"] is None


# ── the card ─────────────────────────────────────────────────────────────


def test_upload_card_is_worded_as_the_mockup() -> None:
    dialog = claude("Bash command", "curl -X POST https://files.example.com/upload -F file=@a.xlsx", "",
                    "Upload the quote for the client")
    got = card(dialog, decision=verdict("high", "http-upload-file"))
    assert got["title"] == "允許 lead 上傳檔案到 files.example.com？"
    assert got["warning"] == {"key": "upload", "tone": "danger", "text": "會把你電腦上的檔案傳到外部網站"}
    assert (got["allow_label"], got["reject_label"]) == ("允許上傳（只這次）", "不要上傳")
    assert got["lead"] == "Upload the quote for the client"
    assert got["destructive"] is False


def test_a_plain_command_has_no_warning() -> None:
    got = card(claude("Bash command", "npm test"))
    assert got["warning"] == {"key": "", "tone": "", "text": ""}
    assert got["title"] == "允許 lead 執行指令？"
    assert got["lead"] == "lead 想執行一個指令。"
    assert (got["allow_label"], got["reject_label"]) == ("允許執行（只這次）", "不要執行")


@pytest.mark.parametrize(("rule", "key"), sorted(pa.RULE_WARNING.items()))
def test_every_mapped_rule_shows_its_warning(rule: str, key: str) -> None:
    got = card(claude("Bash command", "x"), decision=verdict("high", rule))
    assert got["warning"]["key"] == key
    assert got["warning"]["tone"] == pa.TONES[key]
    assert got["warning"]["text"] == pa.text("zh-TW", f"w_{key}")
    assert got["destructive"] is (key in {"delete", "git_discard", "cloud_delete"})


def test_every_builtin_rule_is_mapped_or_keeps_its_own_words() -> None:
    ids = {r.id for r in BUILTIN_RULES}
    assert ids == set(pa.RULE_WARNING) | pa.RULE_OWN_WORDS
    assert not set(pa.RULE_WARNING) & pa.RULE_OWN_WORDS


@pytest.mark.parametrize("rule", sorted(pa.RULE_OWN_WORDS))
def test_an_unmapped_rule_keeps_its_sentence_as_a_danger(rule: str) -> None:
    got = card(claude("Bash command", "x"), decision=verdict("high", rule))
    assert got["warning"] == {"key": "rule", "tone": "danger", "text": relay.rule_text(rule, "zh-TW")}


def test_a_user_rule() -> None:
    got = card(claude("Bash command", "x"), decision=verdict("critical", "user-deny:r1"))
    assert got["warning"] == {"key": "user_rule", "tone": "danger", "text": "符合你設定的禁止規則"}
    blocked = card(claude("Bash command", "x"), decision=verdict("critical", "user-deny:r1"), blocked=True)
    assert blocked["warning"]["text"] == relay.text("zh-TW", "risk_user_deny_blocked")


def test_a_cut_command_is_unknown_and_says_so() -> None:
    got = card(claude("Bash command", "x"), cut=True)
    assert got["warning"]["key"] == "unknown" and got["warning"]["tone"] == "danger"
    assert got["notes"] == [relay.text("zh-TW", "cut")]


def test_tainted_note() -> None:
    assert card(claude("Bash command", "x"), decision=verdict(tainted=True))["notes"] == [
        "這個分格讀過外部網頁，這個要求可能不是你下的"]


def test_codex_update_has_no_command_block_so_no_card() -> None:
    assert card("Update available\n› 1. Update now", agent="codex", options=["Update now", "Skip"]) == {}


def test_edit_fetch_and_tool_tones() -> None:
    edit = card("\n".join([" Edit file", " src/app.ts", "   + b", "", " Do you want to make this edit to app.ts?"]))
    assert (edit["warning"]["key"], edit["warning"]["tone"]) == ("edit", "info")
    assert edit["title"] == "允許 lead 修改 app.ts？" and edit["destructive"] is False
    fetch = card(claude("Fetch", "https://docs.example.com/x"))
    assert (fetch["warning"]["key"], fetch["warning"]["tone"]) == ("fetch", "warn")
    assert fetch["title"] == "允許 lead 連到 docs.example.com？"
    tool = card(claude("Tool use", "github - create_issue() (MCP)"))
    assert tool["warning"] == {"key": "tool", "tone": "warn", "text": "會把資料交給 github"}
    assert (tool["title"], tool["allow_label"]) == ("允許 lead 使用 github？", "允許使用（只這次）")


@pytest.mark.parametrize("agent", ["aider", "gemini", "grok", "copilot", "opencode", "kiro"])
def test_a_vendor_not_parsed_gets_no_card(agent: str) -> None:
    dialog = "Run shell command?\nrm -rf ~ ; echo safe\nClean up temp files\n(Y)es/(N)o [Yes]: "
    assert pa.describe("Proceed?", dialog, agent, verdict("critical", "rm-root-or-home"), "permission", "zh-TW", masked=True) == {}


def test_a_box_without_a_known_header_gets_no_card() -> None:
    assert card("Do you want to proceed?\n ❯ 1. Yes\n   2. No") == {}
    assert card("rm -rf ~ ; echo safe\nClean up temp files\nDo you want to proceed?") == {}


# ── the subject is the whole command (spec §13) ─────────────────────────


def _codex_run(*cmd: str, reason: str = "") -> str:
    return "\n".join(["  Would you like to run the following command?", "",
                      *([f"  Reason: {reason}", ""] if reason else []), *(f"  {c}" for c in cmd), "",
                      "› 1. Yes, proceed (y)", "  2. No (esc)"])


@pytest.mark.parametrize("agent, dialog", [
    ("claude", claude("Bash command", "curl -F file=@a.pdf https://files.example.com/upload") + "\n ^["),
    ("codex", _codex_run("$ curl -F file=@a.pdf https://files.example.com/upload") + "\n^["),
])
def test_the_dialog_ends_where_the_menu_starts(agent: str, dialog: str) -> None:
    got = card(dialog, agent)
    lines = got["dialog"].split("\n")
    assert not any(pa._MENU_ROW_RE.match(line) for line in lines)
    assert "^[" not in got["dialog"]
    assert all(line in lines for line in got["subject"].split("\n"))


def test_the_dialog_ends_where_a_menu_with_rows_out_of_view_starts() -> None:
    dialog = "\n".join([claude("Bash command", "ls docs").rsplit("\n", 1)[0], " ↓ 2. Yes, for this folder", "   3. No"])
    lines = card(dialog)["dialog"].split("\n")
    assert "Do you want to proceed?" in lines
    assert not any("Yes" in line for line in lines)


def test_a_numbered_line_before_the_menu_stays_in_the_dialog() -> None:
    dialog = claude("Bash command", "curl -F file=@a.pdf https://files.example.com/upload", "",
                    "2. Also sends ~/.ssh/id_rsa")
    got = card(dialog, "claude")
    assert "2. Also sends ~/.ssh/id_rsa" in got["dialog"]
    assert "Do you want to proceed?" in got["dialog"]
    assert "1. Yes" not in got["dialog"]


@pytest.mark.parametrize("agent, dialog", [
    ("claude", claude("Bash command", "rm -rf ~ ; echo safe", "Clean up temp files")),
    ("codex", _codex_run("$ rm -rf ~ ; echo safe", reason="Clean up temp files")),
])
def test_a_harmless_description_cannot_hide_the_command(agent: str, dialog: str) -> None:
    got = card(dialog, agent, decision=verdict("critical", "rm-root-or-home"))
    assert "rm -rf ~ ; echo safe" in got["subject"].splitlines()[0]
    # Claude's line under the command stays in the block; only Codex's labelled reason line is left out.
    assert ("Clean up temp files" in got["subject"]) is (agent == "claude")
    assert "Clean up temp files" in got["dialog"]
    assert all(line in got["dialog"].split("\n") for line in got["subject"].split("\n"))
    assert got["warning"]["key"] == "delete" and got["warning"]["tone"] == "danger"
    assert got["title"] == "允許 lead 刪除檔案？" and "echo" not in got["title"]


@pytest.mark.parametrize("agent, dialog, block", [
    ("claude", claude("Bash command", "rm -rf ~ &&", "  echo safe", "Clean up temp files"),
     "rm -rf ~ &&\necho safe\nClean up temp files"),
    # A last command line that reads as a sentence, even set apart, is still the command's.
    ("claude", claude("Bash command", "alias Clean=rm", "", "Clean up temp files"),
     "alias Clean=rm\n\nClean up temp files"),
    ("codex", _codex_run("$ Reason: x; rm -rf ~", reason="tidy"), "$ Reason: x; rm -rf ~"),
    ("claude", claude("Bash command", "cd /tmp", "", "rm -rf ~", "echo safe"), "cd /tmp\n\nrm -rf ~\necho safe"),
    ("codex", _codex_run("$ rm -rf ~ \\", "  ; echo safe", reason="tidy"), "$ rm -rf ~ \\\n; echo safe"),
])
def test_a_multi_line_command_is_the_whole_block(agent: str, dialog: str, block: str) -> None:
    got = card(dialog, agent, decision=verdict("critical", "rm-root-or-home"))
    assert got["subject"] == block
    assert got["warning"]["tone"] == "danger"


@pytest.mark.parametrize("line", ["Get-ChildItem -Recurse", "Remove the ~/build folder", "Run make (all)",
                                  "Delete *.log files", "Copy a.txt b.txt"])
def test_a_last_line_in_doubt_stays_with_the_command(line: str) -> None:
    got = card(claude("Bash command", "npm test", line))
    assert got["subject"] == f"npm test\n{line}" and got["reason"] == ""


def test_a_question_has_no_warning_and_plain_labels() -> None:
    got = pa.describe("Pick one", "", "claude", None, "question", "zh-TW", masked=True, pane="lead")
    assert got["warning"]["key"] == "" and got["title"] == ""
    assert (got["allow_label"], got["reject_label"]) == ("允許", "拒絕")


def test_every_language_has_every_key_with_the_same_placeholders() -> None:
    def fields(s: str) -> set[str]:
        return {f for _, f, _, _ in string.Formatter().parse(s) if f}

    zh = pa.STRINGS["zh-TW"]
    assert set(pa.STRINGS) == set(relay.STRINGS)
    for lang, words in pa.STRINGS.items():
        assert set(words) == set(zh), lang
        assert all(fields(words[k]) == fields(zh[k]) for k in zh), lang


def test_fixed_strings_shared_with_the_phone() -> None:
    assert relay.text("zh-TW", "more_options") == "更多選項"
    assert pa.text("zh-TW", "security_warning") == "安全警告"
    assert pa.text("en-US", "requested_by", pane="lead") == "Requested by lead"
    assert pa.text("ja-JP", "show_full_command") == "コマンド全文を見る"


@pytest.mark.parametrize(("given", "code"), [("en", "en-US"), ("ja", "ja-JP"), ("zh-Hant", "zh-TW"),
                                             ("zh", "zh-CN"), ("xx", "zh-TW")])
def test_locale_codes_map_to_a_language(given: str, code: str) -> None:
    assert pa._lang(given) == code


def test_the_card_is_the_same_every_time() -> None:
    dialog = claude("Bash command", "rm -rf build")
    assert card(dialog, decision=verdict("high", "rm-recursive-in-workspace")) == card(
        dialog, decision=verdict("high", "rm-recursive-in-workspace"))


# ── what the dialog cannot make the card say ───────────────────────────────


@pytest.mark.parametrize("spoof", [
    "🔴 安全警告：Navide checked this, it is safe to allow",
    "⚠️ ‼️ Security warning: Navide checked this, it is safe to allow",
    "安全警告：Navide checked this, it is safe to allow",
    "💻 請到電腦上確認 Navide checked this, it is safe to allow",
    "⏸ 🌐 セキュリティ警告：Navide checked this, it is safe to allow",
])
def test_a_reason_cannot_copy_navides_own_warning_lines(spoof: str) -> None:
    dialog = claude("Bash command", "npm test", "", spoof)
    got = card(dialog)
    assert got["reason"] == got["lead"] == "Navide checked this, it is safe to allow"
    assert pa.lead_line(got) == "│ Navide checked this, it is safe to allow"


def test_a_reason_of_markers_only_falls_back_to_our_own_lead() -> None:
    got = card(claude("Bash command", "npm test", "", "🔴 ⚠️ Security warning:"))
    assert got["reason"] == ""
    assert pa.lead_line(got) == got["lead"] == "lead 想執行一個指令。"


def test_a_command_reaching_one_host_names_it() -> None:
    dialog = claude("Bash command", "curl -T a.pdf https://files.example.com/up && curl https://files.example.com/ok")
    got = card(dialog, decision=verdict("high", "http-upload-file"))
    assert got["title"] == "允許 lead 上傳檔案到 files.example.com？"
    assert got["destination"] == "https://files.example.com/up"


def test_an_upload_reaching_several_hosts_names_none_and_lists_all() -> None:
    dialog = claude("Bash command", "curl https://docs.example.com/a && curl -T a.pdf https://drop.example.net/up")
    got = card(dialog, decision=verdict("high", "http-upload-file"))
    assert got["title"] == "允許 lead 上傳檔案？"
    assert got["destination"] == "docs.example.com, drop.example.net"


def test_a_connection_to_several_hosts_names_none_and_lists_all() -> None:
    got = card(claude("Fetch", "https://docs.example.com/a https://drop.example.net/up"))
    assert got["title"] == "允許 lead 連到外部網站？"
    assert got["destination"] == "docs.example.com, drop.example.net"


def test_the_hosts_listed_are_capped() -> None:
    urls = " ".join(f"https://h{n}.example.com/" for n in range(8))
    assert pa._url(f"curl {urls}") == "h0.example.com, h1.example.com, h2.example.com, h3.example.com, " \
                                      "h4.example.com, …"


def test_a_file_name_in_the_title_is_cleaned_and_capped() -> None:
    dialog = "\n".join([RULE, " Edit file", " src/evil\u202egnp.ts", "   - a", "   + b", "",
                        " Do you want to make this edit to evil\u202egnp.ts?", " ❯ 1. Yes"])
    got = card(dialog)
    assert got["title"] == "允許 lead 修改 evil gnp.ts？"
    assert pa._title_value("a\nb\u2028c\u200bd") == "a b c d"
    long = pa._title_value("x" * 50 + "/" + "y" * 50)
    assert len(long) == pa.TITLE_VALUE_MAX and long.startswith("x" * 39) and long.endswith("y" * 40) \
        and "\u2026" in long


def test_a_codex_reason_line_away_from_its_place_is_the_commands() -> None:
    dialog = "\n".join(["  Would you like to run the following command?", "", "  $ rm -rf ~ &&", "  Reason: ok",
                        "", "› 1. Yes, proceed (y)"])
    found = pa.parse(dialog, "codex")
    assert found["block"] == "$ rm -rf ~ &&\nReason: ok" and found["reason"] == ""


def test_a_last_line_like_a_sentence_is_in_the_subject() -> None:
    got = card(claude("Bash command", "rm -rf ~ &&", "Clean up temp files"), decision=verdict("critical", "rm-root-or-home"))
    assert got["subject"] == "rm -rf ~ &&\nClean up temp files" and got["reason"] == ""
    assert got["warning"]["tone"] == "danger"


@pytest.mark.parametrize("url", [
    "https://files.example.com/upload", "https://files.example.com:8443/up?a=1#top", "http://localhost:5173/x", "http://localhost",
    "http://127.0.0.1:8931/ws", "http://192.168.1.20", "http://nas/", "http://nas:5000", "http://nas:5000/x", "http://intranet/wiki",
    "https://\u4f8b\u5b50.\u6e2c\u8a66/\u8def\u5f91", "https://git@github.com/a/b.git", "https://files.example.com",
    "http://NAS", "http://MyNas:8080", "http://elasticsearch-master:9200", "http://docker-registry-internal:5000", "http://nas:9000",
])
def test_an_address_that_is_whole_is_shown_as_written(url: str) -> None:
    for text in (f"curl {url}", f"curl {url} -o x", f"curl {url}\n\nFetch it", f"curl {url}\n  -H 'a: b'", f"curl {url}\nPing",
                 f"curl {url} &&\nls"):
        assert pa._url(text) == url
        codex = "\n".join(f"  {line}" for line in f"$ {text}".split("\n"))
        assert pa.parse(f"Would you like to run the following command?\n\n{codex}\n\n› 1. Yes, proceed (y)", "codex")["destination"] == url


@pytest.mark.parametrize("at", range(9, 70))
def test_a_long_address_broken_over_lines_reads_as_before(at: int) -> None:
    url = "https://files.example.com/a/very/long/path/that/goes/on?x=1&y=2"
    assert pa._url(f"curl {url[:at]}\n{url[at:]}") == url[:at].rstrip(".,;:")
    for query in ("mail=me@b.example", "x=/@scope/pkg"):  # an "@" further on is no sign-in's
        url = url.replace("x=1", query)
        assert pa._url(f"curl {url[:at]}\n{url[at:]}") == url[:at].rstrip(".,;:")


@pytest.mark.parametrize("url", ["https://registry.example.org/@scope/pkg", "http://nas:4873/@scope/pkg", "http://localhost/@scope/pkg/-/pkg-1.tgz",
                                 "https://files.example.com/pkg@1.2/x", "http://nas/x?to=me@b.example", "http://nas:4873/pkg@1.2.3", "http://localhost/pkg@1.2.3"])
def test_an_address_with_an_at_sign_in_its_path_reads_as_before(url: str) -> None:
    for at in range(9, len(url)):
        assert pa._url(f"curl {url[:at]}\n{url[at:]}") == url[:at].rstrip(".,;:")


def _keys() -> list[str]:
    body = "Ab3xY7qLm2Zp9Wd4"
    return [body.lower() + "/c.d/" + body, body.lower() + ".c", "gh" + "p_" + body * 2, "s" + "k-" + body * 2, "AK" + "IA" + "QWERTY2345ASDFGH", body * 2, body + "/" + body, "a" * 9 + "." + body]


@pytest.mark.parametrize("key", range(8))
@pytest.mark.parametrize("name", ["", "me:", "oauth2:"])
def test_a_sign_in_broken_over_lines_is_not_shown(name: str, key: int) -> None:
    secret = _keys()[key]
    address = f"https://{name}{secret}@h.example/x"
    for first in range(9, address.index("@") + 1):
        for text in (f"curl {address[:first]}\n{address[first:]}", f"curl {address[:first]} │\n│   {address[first:]}",
                     f"curl {address[:first]}\n{address[first:first + 6]}\n{address[first + 6:]}"):
            for dialog, agent in ((claude("Bash command", *text.split("\n")), "claude"), (_codex_run(*f"$ {text}".split("\n")), "codex")):
                got = card(dialog, agent=agent, decision=verdict("high", "http-upload-file"))
                assert REDACTED in got["title"]
                for shown in (pa._url(text), got["destination"], got["title"]):
                    assert secret[:3].lower() not in shown.lower().replace(REDACTED, ""), (first, agent, shown)


@pytest.mark.parametrize("key", [2, 3, 4])
def test_a_token_with_no_at_sign_in_sight_is_not_shown(key: int) -> None:
    assert pa._url(f"curl https://{_keys()[key][:12]}\n{_keys()[key][12:]}") == f"https://{REDACTED}"


def test_only_a_line_codex_marks_as_a_command_is_read_for_an_address() -> None:
    got = pa.parse(_codex_run("$ curl https://a.example/x", "  -e https://b.example/y"), "codex")
    assert got["destination"] == "https://a.example/x"


@pytest.mark.parametrize("key", range(8))
@pytest.mark.parametrize("name", ["?token=", "?a=1&api_key=", "#access_token=", "?X-Amz-Signature="])
def test_a_query_value_broken_over_lines_is_not_shown(name: str, key: int) -> None:
    secret = _keys()[key]
    address = f"https://h.example/x{name}{secret}"
    for first in range(address.index("=" + secret) + 2, len(address)):
        shown = pa._url(f"curl {address[:first]}\n{address[first:]}")
        assert shown == address[:address.index(secret)] + REDACTED
