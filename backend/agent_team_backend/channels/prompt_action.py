"""What a CLI permission prompt asks for, in the user's words: the card fields
the chat relay (Telegram, Discord, Slack …), the desktop and the phone show.

``describe`` reads the CLI's own dialog (Claude Code's box, Codex's "Would you
like to …" box; any other vendor: action "other") and Navide Guard's verdict,
and returns::

    {
      "subject": str,       # the complete command block the CLI's box shows, every line
                            # (see "Subject rules" below)
      "dialog": str,        # the whole dialog the subject was taken from: the box's lines
                            # (header, command, description, question, menu), box-drawing
                            # borders and padding dropped per line; holds every subject line
      "action": "command" | "edit" | "fetch" | "tool" | "other",
      "destination": str,   # fetch: the URL; edit: the file path; tool: the service
                            # (mcp__github__x -> "github"); command: its URL when all its
                            # URLs are on one host, else every distinct host
                            # ("a.example, b.example"), else ""
      "reason": str,        # the CLI's own description line, without leading emoji or
                            # words that copy Navide's warning/notice lines; "" if none.
                            # It is the CLI's words: show it quoted, never as a header
      "lead": str,          # reason, or "<pane> wants to <verb>." (ours) when there is none
      "warning": {"key": str, "tone": "danger" | "warn" | "info" | "", "text": str},
      "destructive": bool,  # warning.key deletes or overwrites (delete, git_discard, cloud_delete)
      "notes": [str],       # extra lines: outside content read, command cut off
      "more_options": [{"option": int, "label": str, "permanent": bool}],
                            # every menu row besides allow (row 1) and the refusal, as
                            # 更多選項 lists them; answered as {"kind": "question", "option": n}
      "title": str,         # the question, e.g. "允許 lead 上傳檔案到 files.example.com？"
                            # (a host only when the command reaches exactly one)
      "allow_label": str,   # "允許上傳（只這次）"
      "reject_label": str,  # "不要上傳"
    }

A question (kind "question") gets no warning and no title, and the plain
allow / deny labels.

Subject rules (spec §13):

- ``subject`` is the complete command block the CLI shows, read from
  ``command`` (awaitingCommand, the box from its start) when given, else
  ``prompt_text``: for Claude Code every line between the box header and its
  question, for Codex every line of the box but its labelled reason line at
  the place Codex renders it (the box's first line). No line is ever left out
  because of how it reads (a command line can look like a sentence), so a
  description shown in the box stays in ``subject`` too. Never only the last
  part of a command. Control and format characters are dropped; line breaks
  are kept.
- The warning, its tone, the title and the destination are judged on the full
  block (Guard screens the whole box text).
- ``reason`` is for display only. Claude Code: the box's closing line when
  the layout sets it apart (a single line after a blank line), else ""; it
  stays in ``subject``. Codex: its labelled "Reason:" first line.
- Vendors parsed: Claude Code (a box header such as "Bash command") and Codex
  ("Would you like to …"). Any other vendor, or a box
  whose header is not found, cannot have its command told apart: describe
  returns {} (no card), pane.prompt_card returns null and the chat shows
  today's text with the box quoted.
- ``dialog`` is the parsed dialog itself; every ``subject`` line is one of its
  lines, in order (otherwise no card is made).
- Every surface shows the full ``subject``; the chat quotes the box as it is.

WebSocket contract for the desktop (main windows only; change_gate_ws):

    request  {"type": "pane.prompt_card", "payload": {"pane_id": str, "lang": str, "subject"?: str}}
    response {"ok": true, "card": <the dict above> | null}

``card`` is null when the pane is not waiting on a permission prompt (or is
gone), or when its command block cannot be told apart (see above). The card's
``subject`` is always the backend's own full block, never the text sent. A
sent ``subject`` (the window's heading of the prompt it answers, e.g. "command
/ description / Do you want to proceed?") is only a check: null unless it is
contained in the card's ``dialog``, both sides with
the box-drawing borders and padding at each line's ends dropped and
whitespace collapsed. Nothing is sent to any chat and nothing is recorded in Guard's audit.
"""

from __future__ import annotations

import functools
import re
import unicodedata
from typing import Any
from urllib.parse import urlparse

from .redact import REDACTED

DEFAULT_LANGUAGE = "zh-TW"
REASON_MAX = 300
DESTINATION_MAX = 300
#: The most characters a dialog value (host, file, service) takes in a title.
TITLE_VALUE_MAX = 80

#: Every built-in Guard rule (guard/builtin_rules.py) and the warning it shows.
RULE_WARNING: dict[str, str] = {
    **dict.fromkeys(("credential-exfil", "credential-pipe-upload", "http-upload-file", "dynamic-path-read"), "upload"),
    **dict.fromkeys(("credential-access", "dotenv-outside-workspace", "keychain-access", "credential-path-list"),
                    "secrets"),
    **dict.fromkeys(("rm-root-or-home", "rm-workspace-root", "rm-outside-workspace", "rm-recursive-in-workspace",
                     "rm-file-outside-workspace", "rm-unresolved-target"), "delete"),
    **dict.fromkeys(("git-force-push-protected", "git-push-force", "git-reset-hard", "git-clean-force"),
                    "git_discard"),
    **dict.fromkeys(("pipe-download-to-shell", "download-then-exec", "decode-and-exec"), "run_download"),
    **dict.fromkeys(("sudo", "disk-write", "disk-format", "dd"), "root"),
    **dict.fromkeys(("package-publish", "git-push"), "publish"),
    "cloud-destroy": "cloud_delete",
    **dict.fromkeys(("ci-workflow-write", "git-hooks-write", "agent-config-write", "plugin-store-write"), "autorun"),
    **dict.fromkeys(("too-long", "dynamic-stdin-script", "dynamic-command", "eval", "unbalanced-quotes",
                     "nesting-too-deep", "interpreter-inline-code", "stdin-script", "heredoc-unparsed",
                     "untokenizable-shape", "unknown-script", "dynamic-path", "mcp-unknown-mode"), "unknown"),
}
#: Rules no key words well: their warning is the rule's own sentence (relay.rule_text).
RULE_OWN_WORDS = frozenset({"mcp-registry-write", "mcp-process-kill"})

TONES = {"upload": "danger", "secrets": "danger", "delete": "danger", "git_discard": "danger",
         "run_download": "danger", "root": "danger", "publish": "danger", "cloud_delete": "danger",
         "autorun": "danger", "unknown": "danger", "codex_update": "warn", "user_rule": "danger",
         "rule": "danger", "edit": "info", "fetch": "warn", "tool": "warn"}

#: Warnings of what deletes or overwrites: the card's allow button is red.
DESTRUCTIVE_KEYS = frozenset({"delete", "git_discard", "cloud_delete"})

#: The verb a card's title and buttons use, by warning key, else by action.
_VERB_BY_KEY = {"upload": "upload", "delete": "delete", "cloud_delete": "cloud_delete", "publish": "push"}
_VERB_BY_ACTION = {"fetch": "connect", "edit": "edit", "tool": "use", "command": "run", "other": "other"}

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "pane": "這個分格",
        "title_run": "允許 {pane} 執行指令？", "title_upload": "允許 {pane} 上傳檔案？",
        "title_upload_to": "允許 {pane} 上傳檔案到 {host}？", "title_delete": "允許 {pane} 刪除檔案？",
        "title_cloud_delete": "允許 {pane} 刪除雲端上的資料？", "title_push": "允許 {pane} 推送內容？",
        "title_connect": "允許 {pane} 連到外部網站？", "title_connect_to": "允許 {pane} 連到 {host}？",
        "title_edit": "允許 {pane} 修改檔案？", "title_edit_file": "允許 {pane} 修改 {file}？",
        "title_use": "允許 {pane} 使用 {service}？", "title_other": "允許 {pane} 繼續？",
        "allow_run": "允許執行（只這次）", "reject_run": "不要執行",
        "allow_upload": "允許上傳（只這次）", "reject_upload": "不要上傳",
        "allow_delete": "允許刪除（只這次）", "reject_delete": "不要刪除",
        "allow_cloud_delete": "允許刪除（只這次）", "reject_cloud_delete": "不要刪除",
        "allow_push": "允許推送（只這次）", "reject_push": "不要推送",
        "allow_connect": "允許連線（只這次）", "reject_connect": "不要連線",
        "allow_edit": "允許修改（只這次）", "reject_edit": "不要修改",
        "allow_use": "允許使用（只這次）", "reject_use": "不要使用",
        "allow_other": "允許（只這次）", "reject_other": "拒絕",
        "wants_run": "{pane} 想執行一個指令。", "wants_upload": "{pane} 想上傳檔案。",
        "wants_delete": "{pane} 想刪除檔案。", "wants_cloud_delete": "{pane} 想刪除雲端上的資料。",
        "wants_push": "{pane} 想推送內容。", "wants_connect": "{pane} 想連到外部網站。",
        "wants_edit": "{pane} 想修改檔案。", "wants_use": "{pane} 想使用 {service}。", "wants_other": "{pane} 想繼續下一步。",
        "dest_url": "網址：{v}", "dest_file": "檔案：{v}", "dest_service": "服務：{v}",
        "security_warning": "安全警告", "requested_by": "{pane} 提出", "show_full_command": "查看完整指令",
        "danger": "🔴 安全警告：{text}", "warn": "⚠️ {text}",
        "w_upload": "會把你電腦上的檔案傳到外部網站", "w_secrets": "會動到你存放密碼和金鑰的地方",
        "w_delete": "會刪除檔案，刪了就不能復原", "w_git_discard": "會覆蓋或丟掉還沒保存的程式碼",
        "w_run_download": "會執行從網路下載的程式", "w_root": "會用最高權限改動這台電腦",
        "w_publish": "會把內容公開發布出去", "w_cloud_delete": "會刪除雲端上的服務或資料",
        "w_autorun": "會改變之後自動執行的內容", "w_unknown": "看不出這個指令實際會做什麼，請看完整指令再決定",
        "w_codex_update": "會更新這台電腦上的 Codex", "w_user_rule": "符合你設定的禁止規則",
        "w_edit": "會修改專案裡的檔案", "w_fetch": "會連到外部網站", "w_tool": "會把資料交給 {service}",
        "w_tool_any": "會把資料交給外部服務",
        "note_tainted": "這個分格讀過外部網頁，這個要求可能不是你下的",
    },
    "en-US": {
        "pane": "this pane",
        "title_run": "Allow {pane} to run a command?", "title_upload": "Allow {pane} to upload a file?",
        "title_upload_to": "Allow {pane} to upload a file to {host}?", "title_delete": "Allow {pane} to delete files?",
        "title_cloud_delete": "Allow {pane} to delete data in the cloud?", "title_push": "Allow {pane} to publish?",
        "title_connect": "Allow {pane} to connect to an outside website?",
        "title_connect_to": "Allow {pane} to connect to {host}?",
        "title_edit": "Allow {pane} to edit a file?", "title_edit_file": "Allow {pane} to edit {file}?",
        "title_use": "Allow {pane} to use {service}?", "title_other": "Allow {pane} to continue?",
        "allow_run": "Run (just this once)", "reject_run": "Don't run",
        "allow_upload": "Upload (just this once)", "reject_upload": "Don't upload",
        "allow_delete": "Delete (just this once)", "reject_delete": "Don't delete",
        "allow_cloud_delete": "Delete (just this once)", "reject_cloud_delete": "Don't delete",
        "allow_push": "Publish (just this once)", "reject_push": "Don't publish",
        "allow_connect": "Connect (just this once)", "reject_connect": "Don't connect",
        "allow_edit": "Edit (just this once)", "reject_edit": "Don't edit",
        "allow_use": "Use (just this once)", "reject_use": "Don't use",
        "allow_other": "Allow (just this once)", "reject_other": "Deny",
        "wants_run": "{pane} wants to run a command.", "wants_upload": "{pane} wants to upload a file.",
        "wants_delete": "{pane} wants to delete files.", "wants_cloud_delete": "{pane} wants to delete data in the cloud.",
        "wants_push": "{pane} wants to publish content.", "wants_connect": "{pane} wants to connect to an outside website.",
        "wants_edit": "{pane} wants to edit a file.", "wants_use": "{pane} wants to use {service}.",
        "wants_other": "{pane} wants to continue.",
        "dest_url": "Address: {v}", "dest_file": "File: {v}", "dest_service": "Service: {v}",
        "security_warning": "Security warning", "requested_by": "Requested by {pane}", "show_full_command": "Show full command",
        "danger": "🔴 Security warning: {text}", "warn": "⚠️ {text}",
        "w_upload": "Sends a file from your computer to an outside website",
        "w_secrets": "Touches where your passwords and keys are kept",
        "w_delete": "Deletes files, and deleted files can't be recovered",
        "w_git_discard": "Overwrites or throws away code that isn't saved yet",
        "w_run_download": "Runs a program downloaded from the internet",
        "w_root": "Changes this computer with the highest privileges",
        "w_publish": "Publishes content for others to see", "w_cloud_delete": "Deletes services or data in the cloud",
        "w_autorun": "Changes what runs automatically later",
        "w_unknown": "It's not clear what this command will actually do; read the whole command before deciding",
        "w_codex_update": "Updates Codex on this computer", "w_user_rule": "Matches a block rule you set",
        "w_edit": "Changes files in the project", "w_fetch": "Connects to an outside website",
        "w_tool": "Hands data to {service}", "w_tool_any": "Hands data to an outside service",
        "note_tainted": "This pane has read an outside web page; this request may not be yours",
    },
    "ja-JP": {
        "pane": "この pane",
        "title_run": "{pane} にコマンドの実行を許可しますか？", "title_upload": "{pane} にファイルのアップロードを許可しますか？",
        "title_upload_to": "{pane} に {host} へのファイルのアップロードを許可しますか？",
        "title_delete": "{pane} にファイルの削除を許可しますか？",
        "title_cloud_delete": "{pane} にクラウド上のデータの削除を許可しますか？",
        "title_push": "{pane} に公開を許可しますか？", "title_connect": "{pane} に外部サイトへの接続を許可しますか？",
        "title_connect_to": "{pane} に {host} への接続を許可しますか？",
        "title_edit": "{pane} にファイルの変更を許可しますか？", "title_edit_file": "{pane} に {file} の変更を許可しますか？",
        "title_use": "{pane} に {service} の使用を許可しますか？", "title_other": "{pane} に続行を許可しますか？",
        "allow_run": "実行を許可（今回だけ）", "reject_run": "実行しない",
        "allow_upload": "アップロードを許可（今回だけ）", "reject_upload": "アップロードしない",
        "allow_delete": "削除を許可（今回だけ）", "reject_delete": "削除しない",
        "allow_cloud_delete": "削除を許可（今回だけ）", "reject_cloud_delete": "削除しない",
        "allow_push": "公開を許可（今回だけ）", "reject_push": "公開しない",
        "allow_connect": "接続を許可（今回だけ）", "reject_connect": "接続しない",
        "allow_edit": "変更を許可（今回だけ）", "reject_edit": "変更しない",
        "allow_use": "使用を許可（今回だけ）", "reject_use": "使用しない",
        "allow_other": "許可（今回だけ）", "reject_other": "拒否",
        "wants_run": "{pane} がコマンドを実行しようとしています。", "wants_upload": "{pane} がファイルをアップロードしようとしています。",
        "wants_delete": "{pane} がファイルを削除しようとしています。",
        "wants_cloud_delete": "{pane} がクラウド上のデータを削除しようとしています。",
        "wants_push": "{pane} が内容を公開しようとしています。", "wants_connect": "{pane} が外部サイトに接続しようとしています。",
        "wants_edit": "{pane} がファイルを変更しようとしています。", "wants_use": "{pane} が {service} を使おうとしています。",
        "wants_other": "{pane} が続行しようとしています。",
        "dest_url": "URL：{v}", "dest_file": "ファイル：{v}", "dest_service": "サービス：{v}",
        "security_warning": "セキュリティ警告", "requested_by": "{pane} からのリクエスト", "show_full_command": "コマンド全文を見る",
        "danger": "🔴 セキュリティ警告：{text}", "warn": "⚠️ {text}",
        "w_upload": "コンピューター上のファイルを外部サイトに送ります", "w_secrets": "パスワードや鍵の保管場所に触れます",
        "w_delete": "ファイルを削除します。削除すると元に戻せません", "w_git_discard": "保存していないコードを上書きまたは破棄します",
        "w_run_download": "インターネットからダウンロードしたプログラムを実行します",
        "w_root": "最高権限でこのコンピューターを変更します", "w_publish": "内容を外部に公開します",
        "w_cloud_delete": "クラウド上のサービスやデータを削除します", "w_autorun": "今後自動で実行される内容を変更します",
        "w_unknown": "このコマンドが実際に何をするか判断できません。コマンド全体を確認してから決めてください",
        "w_codex_update": "このコンピューターの Codex を更新します", "w_user_rule": "あなたが設定した禁止ルールに一致",
        "w_edit": "プロジェクト内のファイルを変更します", "w_fetch": "外部サイトに接続します",
        "w_tool": "データを {service} に渡します", "w_tool_any": "データを外部サービスに渡します",
        "note_tainted": "この pane は外部の Web ページを読み込んでいます。この要求はあなたが出したものではない可能性があります",
    },
    "zh-CN": {
        "pane": "这个分格",
        "title_run": "允许 {pane} 执行命令？", "title_upload": "允许 {pane} 上传文件？",
        "title_upload_to": "允许 {pane} 上传文件到 {host}？", "title_delete": "允许 {pane} 删除文件？",
        "title_cloud_delete": "允许 {pane} 删除云端的数据？", "title_push": "允许 {pane} 推送内容？",
        "title_connect": "允许 {pane} 连接外部网站？", "title_connect_to": "允许 {pane} 连接 {host}？",
        "title_edit": "允许 {pane} 修改文件？", "title_edit_file": "允许 {pane} 修改 {file}？",
        "title_use": "允许 {pane} 使用 {service}？", "title_other": "允许 {pane} 继续？",
        "allow_run": "允许执行（仅这次）", "reject_run": "不要执行",
        "allow_upload": "允许上传（仅这次）", "reject_upload": "不要上传",
        "allow_delete": "允许删除（仅这次）", "reject_delete": "不要删除",
        "allow_cloud_delete": "允许删除（仅这次）", "reject_cloud_delete": "不要删除",
        "allow_push": "允许推送（仅这次）", "reject_push": "不要推送",
        "allow_connect": "允许连接（仅这次）", "reject_connect": "不要连接",
        "allow_edit": "允许修改（仅这次）", "reject_edit": "不要修改",
        "allow_use": "允许使用（仅这次）", "reject_use": "不要使用",
        "allow_other": "允许（仅这次）", "reject_other": "拒绝",
        "wants_run": "{pane} 想执行一个命令。", "wants_upload": "{pane} 想上传文件。",
        "wants_delete": "{pane} 想删除文件。", "wants_cloud_delete": "{pane} 想删除云端的数据。",
        "wants_push": "{pane} 想推送内容。", "wants_connect": "{pane} 想连接外部网站。",
        "wants_edit": "{pane} 想修改文件。", "wants_use": "{pane} 想使用 {service}。", "wants_other": "{pane} 想继续下一步。",
        "dest_url": "网址：{v}", "dest_file": "文件：{v}", "dest_service": "服务：{v}",
        "security_warning": "安全警告", "requested_by": "{pane} 提出", "show_full_command": "查看完整指令",
        "danger": "🔴 安全警告：{text}", "warn": "⚠️ {text}",
        "w_upload": "会把你电脑上的文件传到外部网站", "w_secrets": "会动到你存放密码和密钥的地方",
        "w_delete": "会删除文件，删了就不能恢复", "w_git_discard": "会覆盖或丢掉还没保存的代码",
        "w_run_download": "会运行从网上下载的程序", "w_root": "会用最高权限改动这台电脑",
        "w_publish": "会把内容公开发布出去", "w_cloud_delete": "会删除云端的服务或数据",
        "w_autorun": "会改变之后自动运行的内容", "w_unknown": "看不出这个命令实际会做什么，请看完整命令再决定",
        "w_codex_update": "会更新这台电脑上的 Codex", "w_user_rule": "符合你设置的禁止规则",
        "w_edit": "会修改项目里的文件", "w_fetch": "会连接外部网站", "w_tool": "会把数据交给 {service}",
        "w_tool_any": "会把数据交给外部服务",
        "note_tainted": "这个分格读过外部网页，这个请求可能不是你发出的",
    },
    "ko-KR": {
        "pane": "이 패널",
        "title_run": "{pane}의 명령 실행을 허용할까요?", "title_upload": "{pane}의 파일 업로드를 허용할까요?",
        "title_upload_to": "{pane}의 {host} 파일 업로드를 허용할까요?", "title_delete": "{pane}의 파일 삭제를 허용할까요?",
        "title_cloud_delete": "{pane}의 클라우드 데이터 삭제를 허용할까요?", "title_push": "{pane}의 게시를 허용할까요?",
        "title_connect": "{pane}의 외부 사이트 연결을 허용할까요?", "title_connect_to": "{pane}의 {host} 연결을 허용할까요?",
        "title_edit": "{pane}의 파일 수정을 허용할까요?", "title_edit_file": "{pane}의 {file} 수정을 허용할까요?",
        "title_use": "{pane}의 {service} 사용을 허용할까요?", "title_other": "{pane}의 진행을 허용할까요?",
        "allow_run": "실행 허용(이번만)", "reject_run": "실행 안 함",
        "allow_upload": "업로드 허용(이번만)", "reject_upload": "업로드 안 함",
        "allow_delete": "삭제 허용(이번만)", "reject_delete": "삭제 안 함",
        "allow_cloud_delete": "삭제 허용(이번만)", "reject_cloud_delete": "삭제 안 함",
        "allow_push": "게시 허용(이번만)", "reject_push": "게시 안 함",
        "allow_connect": "연결 허용(이번만)", "reject_connect": "연결 안 함",
        "allow_edit": "수정 허용(이번만)", "reject_edit": "수정 안 함",
        "allow_use": "사용 허용(이번만)", "reject_use": "사용 안 함",
        "allow_other": "허용(이번만)", "reject_other": "거부",
        "wants_run": "{pane}에서 명령을 실행하려고 해요.", "wants_upload": "{pane}에서 파일을 업로드하려고 해요.",
        "wants_delete": "{pane}에서 파일을 삭제하려고 해요.", "wants_cloud_delete": "{pane}에서 클라우드 데이터를 삭제하려고 해요.",
        "wants_push": "{pane}에서 내용을 게시하려고 해요.", "wants_connect": "{pane}에서 외부 사이트에 연결하려고 해요.",
        "wants_edit": "{pane}에서 파일을 수정하려고 해요.", "wants_use": "{pane}에서 {service} 서비스를 사용하려고 해요.",
        "wants_other": "{pane}에서 계속 진행하려고 해요.",
        "dest_url": "주소: {v}", "dest_file": "파일: {v}", "dest_service": "서비스: {v}",
        "security_warning": "보안 경고", "requested_by": "{pane}의 요청", "show_full_command": "전체 명령 보기",
        "danger": "🔴 보안 경고: {text}", "warn": "⚠️ {text}",
        "w_upload": "컴퓨터의 파일을 외부 사이트로 보내요", "w_secrets": "비밀번호와 키를 보관하는 곳을 건드려요",
        "w_delete": "파일을 삭제해요. 삭제하면 되돌릴 수 없어요", "w_git_discard": "저장하지 않은 코드를 덮어쓰거나 버려요",
        "w_run_download": "인터넷에서 내려받은 프로그램을 실행해요", "w_root": "최고 권한으로 이 컴퓨터를 변경해요",
        "w_publish": "내용을 외부에 공개해요", "w_cloud_delete": "클라우드의 서비스나 데이터를 삭제해요",
        "w_autorun": "앞으로 자동으로 실행될 내용을 바꿔요",
        "w_unknown": "이 명령이 실제로 무엇을 할지 알 수 없어요. 전체 명령을 확인하고 결정하세요",
        "w_codex_update": "이 컴퓨터의 Codex를 업데이트해요", "w_user_rule": "직접 설정한 차단 규칙과 일치해요",
        "w_edit": "프로젝트의 파일을 수정해요", "w_fetch": "외부 사이트에 연결해요", "w_tool": "데이터를 {service} 서비스에 넘겨요",
        "w_tool_any": "데이터를 외부 서비스에 넘겨요",
        "note_tainted": "이 패널은 외부 웹 페이지를 읽었어요. 이 요청은 직접 보낸 것이 아닐 수 있어요",
    },
    "es-ES": {
        "pane": "este panel",
        "title_run": "¿Permitir que {pane} ejecute un comando?", "title_upload": "¿Permitir que {pane} suba un archivo?",
        "title_upload_to": "¿Permitir que {pane} suba un archivo a {host}?",
        "title_delete": "¿Permitir que {pane} borre archivos?",
        "title_cloud_delete": "¿Permitir que {pane} borre datos en la nube?", "title_push": "¿Permitir que {pane} publique?",
        "title_connect": "¿Permitir que {pane} se conecte a un sitio externo?",
        "title_connect_to": "¿Permitir que {pane} se conecte a {host}?",
        "title_edit": "¿Permitir que {pane} modifique un archivo?", "title_edit_file": "¿Permitir que {pane} modifique {file}?",
        "title_use": "¿Permitir que {pane} use {service}?", "title_other": "¿Permitir que {pane} continúe?",
        "allow_run": "Ejecutar (solo esta vez)", "reject_run": "No ejecutar",
        "allow_upload": "Subir (solo esta vez)", "reject_upload": "No subir",
        "allow_delete": "Borrar (solo esta vez)", "reject_delete": "No borrar",
        "allow_cloud_delete": "Borrar (solo esta vez)", "reject_cloud_delete": "No borrar",
        "allow_push": "Publicar (solo esta vez)", "reject_push": "No publicar",
        "allow_connect": "Conectar (solo esta vez)", "reject_connect": "No conectar",
        "allow_edit": "Modificar (solo esta vez)", "reject_edit": "No modificar",
        "allow_use": "Usar (solo esta vez)", "reject_use": "No usar",
        "allow_other": "Permitir (solo esta vez)", "reject_other": "Rechazar",
        "wants_run": "{pane} quiere ejecutar un comando.", "wants_upload": "{pane} quiere subir un archivo.",
        "wants_delete": "{pane} quiere borrar archivos.", "wants_cloud_delete": "{pane} quiere borrar datos en la nube.",
        "wants_push": "{pane} quiere publicar contenido.", "wants_connect": "{pane} quiere conectarse a un sitio externo.",
        "wants_edit": "{pane} quiere modificar un archivo.", "wants_use": "{pane} quiere usar {service}.",
        "wants_other": "{pane} quiere continuar.",
        "dest_url": "Dirección: {v}", "dest_file": "Archivo: {v}", "dest_service": "Servicio: {v}",
        "security_warning": "Aviso de seguridad", "requested_by": "Solicitado por {pane}", "show_full_command": "Ver el comando completo",
        "danger": "🔴 Aviso de seguridad: {text}", "warn": "⚠️ {text}",
        "w_upload": "Envía un archivo de tu ordenador a un sitio externo",
        "w_secrets": "Accede al lugar donde guardas contraseñas y claves",
        "w_delete": "Borra archivos, y lo borrado no se puede recuperar",
        "w_git_discard": "Sobrescribe o descarta código que aún no está guardado",
        "w_run_download": "Ejecuta un programa descargado de internet",
        "w_root": "Cambia este ordenador con los máximos privilegios",
        "w_publish": "Publica contenido para que otros lo vean", "w_cloud_delete": "Borra servicios o datos en la nube",
        "w_autorun": "Cambia lo que se ejecutará automáticamente más adelante",
        "w_unknown": "No se ve qué hará realmente este comando; lee el comando completo antes de decidir",
        "w_codex_update": "Actualiza Codex en este equipo", "w_user_rule": "Coincide con una regla de bloqueo que configuraste",
        "w_edit": "Modifica archivos del proyecto", "w_fetch": "Se conecta a un sitio externo",
        "w_tool": "Entrega datos a {service}", "w_tool_any": "Entrega datos a un servicio externo",
        "note_tainted": "Este panel ha leído una página web externa; puede que esta solicitud no sea tuya",
    },
    "fr-FR": {
        "pane": "ce volet",
        "title_run": "Autoriser {pane} à exécuter une commande ?",
        "title_upload": "Autoriser {pane} à envoyer un fichier ?",
        "title_upload_to": "Autoriser {pane} à envoyer un fichier vers {host} ?",
        "title_delete": "Autoriser {pane} à supprimer des fichiers ?",
        "title_cloud_delete": "Autoriser {pane} à supprimer des données dans le cloud ?",
        "title_push": "Autoriser {pane} à publier ?",
        "title_connect": "Autoriser {pane} à se connecter à un site externe ?",
        "title_connect_to": "Autoriser {pane} à se connecter à {host} ?",
        "title_edit": "Autoriser {pane} à modifier un fichier ?",
        "title_edit_file": "Autoriser {pane} à modifier {file} ?",
        "title_use": "Autoriser {pane} à utiliser {service} ?", "title_other": "Autoriser {pane} à continuer ?",
        "allow_run": "Exécuter (cette fois)", "reject_run": "Ne pas exécuter",
        "allow_upload": "Envoyer (cette fois)", "reject_upload": "Ne pas envoyer",
        "allow_delete": "Supprimer (cette fois)", "reject_delete": "Ne pas supprimer",
        "allow_cloud_delete": "Supprimer (cette fois)", "reject_cloud_delete": "Ne pas supprimer",
        "allow_push": "Publier (cette fois)", "reject_push": "Ne pas publier",
        "allow_connect": "Se connecter (cette fois)", "reject_connect": "Ne pas se connecter",
        "allow_edit": "Modifier (cette fois)", "reject_edit": "Ne pas modifier",
        "allow_use": "Utiliser (cette fois)", "reject_use": "Ne pas utiliser",
        "allow_other": "Autoriser (cette fois)", "reject_other": "Refuser",
        "wants_run": "{pane} veut exécuter une commande.", "wants_upload": "{pane} veut envoyer un fichier.",
        "wants_delete": "{pane} veut supprimer des fichiers.",
        "wants_cloud_delete": "{pane} veut supprimer des données dans le cloud.",
        "wants_push": "{pane} veut publier du contenu.", "wants_connect": "{pane} veut se connecter à un site externe.",
        "wants_edit": "{pane} veut modifier un fichier.", "wants_use": "{pane} veut utiliser {service}.",
        "wants_other": "{pane} veut continuer.",
        "dest_url": "Adresse : {v}", "dest_file": "Fichier : {v}", "dest_service": "Service : {v}",
        "security_warning": "Avertissement de sécurité", "requested_by": "Demandé par {pane}", "show_full_command": "Voir la commande complète",
        "danger": "🔴 Avertissement de sécurité\u00a0: {text}", "warn": "⚠️ {text}",
        "w_upload": "Envoie un fichier de votre ordinateur vers un site externe",
        "w_secrets": "Touche à l’endroit où sont rangés vos mots de passe et clés",
        "w_delete": "Supprime des fichiers, sans retour possible",
        "w_git_discard": "Écrase ou jette du code pas encore enregistré",
        "w_run_download": "Exécute un programme téléchargé sur Internet",
        "w_root": "Modifie cet ordinateur avec les droits les plus élevés",
        "w_publish": "Publie du contenu pour que d’autres le voient",
        "w_cloud_delete": "Supprime des services ou des données dans le cloud",
        "w_autorun": "Change ce qui s’exécutera automatiquement plus tard",
        "w_unknown": "Impossible de voir ce que cette commande fera vraiment ; lisez-la en entier avant de décider",
        "w_codex_update": "Met à jour Codex sur cet ordinateur",
        "w_user_rule": "Correspond à une règle de blocage que vous avez définie",
        "w_edit": "Modifie des fichiers du projet", "w_fetch": "Se connecte à un site externe",
        "w_tool": "Transmet des données à {service}", "w_tool_any": "Transmet des données à un service externe",
        "note_tainted": "Ce volet a lu une page web externe ; cette demande ne vient peut-être pas de vous",
    },
    "de-DE": {
        "pane": "diesen Bereich",
        "title_run": "{pane} einen Befehl ausführen lassen?", "title_upload": "{pane} eine Datei hochladen lassen?",
        "title_upload_to": "{pane} eine Datei auf {host} hochladen lassen?", "title_delete": "{pane} Dateien löschen lassen?",
        "title_cloud_delete": "{pane} Daten in der Cloud löschen lassen?", "title_push": "{pane} veröffentlichen lassen?",
        "title_connect": "{pane} mit einer externen Website verbinden lassen?",
        "title_connect_to": "{pane} mit {host} verbinden lassen?",
        "title_edit": "{pane} eine Datei ändern lassen?", "title_edit_file": "{pane} {file} ändern lassen?",
        "title_use": "{pane} {service} verwenden lassen?", "title_other": "{pane} weitermachen lassen?",
        "allow_run": "Ausführen (nur dieses Mal)", "reject_run": "Nicht ausführen",
        "allow_upload": "Hochladen (nur dieses Mal)", "reject_upload": "Nicht hochladen",
        "allow_delete": "Löschen (nur dieses Mal)", "reject_delete": "Nicht löschen",
        "allow_cloud_delete": "Löschen (nur dieses Mal)", "reject_cloud_delete": "Nicht löschen",
        "allow_push": "Veröffentlichen (nur dieses Mal)", "reject_push": "Nicht veröffentlichen",
        "allow_connect": "Verbinden (nur dieses Mal)", "reject_connect": "Nicht verbinden",
        "allow_edit": "Ändern (nur dieses Mal)", "reject_edit": "Nicht ändern",
        "allow_use": "Verwenden (nur dieses Mal)", "reject_use": "Nicht verwenden",
        "allow_other": "Erlauben (nur dieses Mal)", "reject_other": "Ablehnen",
        "wants_run": "{pane} möchte einen Befehl ausführen.", "wants_upload": "{pane} möchte eine Datei hochladen.",
        "wants_delete": "{pane} möchte Dateien löschen.", "wants_cloud_delete": "{pane} möchte Daten in der Cloud löschen.",
        "wants_push": "{pane} möchte Inhalte veröffentlichen.",
        "wants_connect": "{pane} möchte sich mit einer externen Website verbinden.",
        "wants_edit": "{pane} möchte eine Datei ändern.", "wants_use": "{pane} möchte {service} verwenden.",
        "wants_other": "{pane} möchte weitermachen.",
        "dest_url": "Adresse: {v}", "dest_file": "Datei: {v}", "dest_service": "Dienst: {v}",
        "security_warning": "Sicherheitswarnung", "requested_by": "Angefragt von {pane}", "show_full_command": "Vollständigen Befehl anzeigen",
        "danger": "🔴 Sicherheitswarnung: {text}", "warn": "⚠️ {text}",
        "w_upload": "Schickt eine Datei von deinem Computer an eine externe Website",
        "w_secrets": "Greift auf den Ort zu, an dem deine Passwörter und Schlüssel liegen",
        "w_delete": "Löscht Dateien; das lässt sich nicht rückgängig machen",
        "w_git_discard": "Überschreibt oder verwirft noch nicht gesicherten Code",
        "w_run_download": "Führt ein aus dem Internet geladenes Programm aus",
        "w_root": "Ändert diesen Computer mit den höchsten Rechten",
        "w_publish": "Veröffentlicht Inhalte für andere", "w_cloud_delete": "Löscht Dienste oder Daten in der Cloud",
        "w_autorun": "Ändert, was später automatisch ausgeführt wird",
        "w_unknown": "Was dieser Befehl wirklich tut, ist nicht erkennbar; lies den ganzen Befehl, bevor du entscheidest",
        "w_codex_update": "Aktualisiert Codex auf diesem Computer",
        "w_user_rule": "Entspricht einer von dir festgelegten Sperrregel",
        "w_edit": "Ändert Dateien im Projekt", "w_fetch": "Verbindet sich mit einer externen Website",
        "w_tool": "Gibt Daten an {service} weiter", "w_tool_any": "Gibt Daten an einen externen Dienst weiter",
        "note_tainted": "Dieser Bereich hat eine externe Webseite gelesen; diese Anfrage kommt vielleicht nicht von dir",
    },
    "pt-BR": {
        "pane": "este painel",
        "title_run": "Permitir que {pane} execute um comando?", "title_upload": "Permitir que {pane} envie um arquivo?",
        "title_upload_to": "Permitir que {pane} envie um arquivo para {host}?",
        "title_delete": "Permitir que {pane} apague arquivos?",
        "title_cloud_delete": "Permitir que {pane} apague dados na nuvem?", "title_push": "Permitir que {pane} publique?",
        "title_connect": "Permitir que {pane} se conecte a um site externo?",
        "title_connect_to": "Permitir que {pane} se conecte a {host}?",
        "title_edit": "Permitir que {pane} altere um arquivo?", "title_edit_file": "Permitir que {pane} altere {file}?",
        "title_use": "Permitir que {pane} use {service}?", "title_other": "Permitir que {pane} continue?",
        "allow_run": "Executar (só desta vez)", "reject_run": "Não executar",
        "allow_upload": "Enviar (só desta vez)", "reject_upload": "Não enviar",
        "allow_delete": "Apagar (só desta vez)", "reject_delete": "Não apagar",
        "allow_cloud_delete": "Apagar (só desta vez)", "reject_cloud_delete": "Não apagar",
        "allow_push": "Publicar (só desta vez)", "reject_push": "Não publicar",
        "allow_connect": "Conectar (só desta vez)", "reject_connect": "Não conectar",
        "allow_edit": "Alterar (só desta vez)", "reject_edit": "Não alterar",
        "allow_use": "Usar (só desta vez)", "reject_use": "Não usar",
        "allow_other": "Permitir (só desta vez)", "reject_other": "Recusar",
        "wants_run": "{pane} quer executar um comando.", "wants_upload": "{pane} quer enviar um arquivo.",
        "wants_delete": "{pane} quer apagar arquivos.", "wants_cloud_delete": "{pane} quer apagar dados na nuvem.",
        "wants_push": "{pane} quer publicar conteúdo.", "wants_connect": "{pane} quer se conectar a um site externo.",
        "wants_edit": "{pane} quer alterar um arquivo.", "wants_use": "{pane} quer usar {service}.",
        "wants_other": "{pane} quer continuar.",
        "dest_url": "Endereço: {v}", "dest_file": "Arquivo: {v}", "dest_service": "Serviço: {v}",
        "security_warning": "Aviso de segurança", "requested_by": "Solicitado por {pane}", "show_full_command": "Ver o comando completo",
        "danger": "🔴 Aviso de segurança: {text}", "warn": "⚠️ {text}",
        "w_upload": "Envia um arquivo do seu computador para um site externo",
        "w_secrets": "Mexe no lugar onde ficam suas senhas e chaves",
        "w_delete": "Apaga arquivos, e o que for apagado não pode ser recuperado",
        "w_git_discard": "Sobrescreve ou descarta código ainda não salvo",
        "w_run_download": "Executa um programa baixado da internet",
        "w_root": "Altera este computador com o nível mais alto de permissão",
        "w_publish": "Publica conteúdo para outras pessoas verem", "w_cloud_delete": "Apaga serviços ou dados na nuvem",
        "w_autorun": "Muda o que vai rodar automaticamente depois",
        "w_unknown": "Não dá para ver o que este comando vai fazer de fato; leia o comando completo antes de decidir",
        "w_codex_update": "Atualiza o Codex neste computador",
        "w_user_rule": "Corresponde a uma regra de bloqueio que você definiu",
        "w_edit": "Altera arquivos do projeto", "w_fetch": "Conecta a um site externo",
        "w_tool": "Entrega dados para {service}", "w_tool_any": "Entrega dados para um serviço externo",
        "note_tainted": "Este painel leu uma página da web externa; este pedido pode não ter vindo de você",
    },
    "ru-RU": {
        "pane": "этой панели",
        "title_run": "Разрешить {pane} выполнить команду?", "title_upload": "Разрешить {pane} загрузить файл?",
        "title_upload_to": "Разрешить {pane} загрузить файл на {host}?", "title_delete": "Разрешить {pane} удалить файлы?",
        "title_cloud_delete": "Разрешить {pane} удалить данные в облаке?", "title_push": "Разрешить {pane} опубликовать?",
        "title_connect": "Разрешить {pane} подключиться к внешнему сайту?",
        "title_connect_to": "Разрешить {pane} подключиться к {host}?",
        "title_edit": "Разрешить {pane} изменить файл?", "title_edit_file": "Разрешить {pane} изменить {file}?",
        "title_use": "Разрешить {pane} использовать {service}?", "title_other": "Разрешить {pane} продолжить?",
        "allow_run": "Выполнить (только сейчас)", "reject_run": "Не выполнять",
        "allow_upload": "Загрузить (только сейчас)", "reject_upload": "Не загружать",
        "allow_delete": "Удалить (только сейчас)", "reject_delete": "Не удалять",
        "allow_cloud_delete": "Удалить (только сейчас)", "reject_cloud_delete": "Не удалять",
        "allow_push": "Опубликовать (только сейчас)", "reject_push": "Не публиковать",
        "allow_connect": "Подключиться (только сейчас)", "reject_connect": "Не подключаться",
        "allow_edit": "Изменить (только сейчас)", "reject_edit": "Не изменять",
        "allow_use": "Использовать (только сейчас)", "reject_use": "Не использовать",
        "allow_other": "Разрешить (только сейчас)", "reject_other": "Отклонить",
        "wants_run": "{pane} хочет выполнить команду.", "wants_upload": "{pane} хочет загрузить файл.",
        "wants_delete": "{pane} хочет удалить файлы.", "wants_cloud_delete": "{pane} хочет удалить данные в облаке.",
        "wants_push": "{pane} хочет опубликовать содержимое.", "wants_connect": "{pane} хочет подключиться к внешнему сайту.",
        "wants_edit": "{pane} хочет изменить файл.", "wants_use": "{pane} хочет использовать {service}.",
        "wants_other": "{pane} хочет продолжить.",
        "dest_url": "Адрес: {v}", "dest_file": "Файл: {v}", "dest_service": "Сервис: {v}",
        "security_warning": "Предупреждение безопасности", "requested_by": "Запрос от {pane}", "show_full_command": "Показать команду целиком",
        "danger": "🔴 Предупреждение безопасности: {text}", "warn": "⚠️ {text}",
        "w_upload": "Отправит файл с вашего компьютера на внешний сайт",
        "w_secrets": "Затронет место, где хранятся ваши пароли и ключи",
        "w_delete": "Удалит файлы, и восстановить их будет нельзя",
        "w_git_discard": "Перезапишет или отбросит ещё не сохранённый код",
        "w_run_download": "Запустит программу, скачанную из интернета",
        "w_root": "Изменит этот компьютер с наивысшими правами",
        "w_publish": "Опубликует содержимое для других", "w_cloud_delete": "Удалит сервисы или данные в облаке",
        "w_autorun": "Изменит то, что будет запускаться автоматически",
        "w_unknown": "Непонятно, что на самом деле сделает эта команда; прочитайте её целиком, прежде чем решать",
        "w_codex_update": "Обновит Codex на этом компьютере", "w_user_rule": "Совпадает с заданным вами правилом запрета",
        "w_edit": "Изменит файлы в проекте", "w_fetch": "Подключится к внешнему сайту",
        "w_tool": "Передаст данные в {service}", "w_tool_any": "Передаст данные внешнему сервису",
        "note_tainted": "Эта панель читала внешнюю веб-страницу; возможно, этот запрос не от вас",
    },
    "vi-VN": {
        "pane": "ô này",
        "title_run": "Cho phép {pane} chạy lệnh?", "title_upload": "Cho phép {pane} tải tệp lên?",
        "title_upload_to": "Cho phép {pane} tải tệp lên {host}?", "title_delete": "Cho phép {pane} xóa tệp?",
        "title_cloud_delete": "Cho phép {pane} xóa dữ liệu trên đám mây?", "title_push": "Cho phép {pane} xuất bản?",
        "title_connect": "Cho phép {pane} kết nối tới trang web bên ngoài?",
        "title_connect_to": "Cho phép {pane} kết nối tới {host}?",
        "title_edit": "Cho phép {pane} sửa tệp?", "title_edit_file": "Cho phép {pane} sửa {file}?",
        "title_use": "Cho phép {pane} dùng {service}?", "title_other": "Cho phép {pane} tiếp tục?",
        "allow_run": "Cho chạy (chỉ lần này)", "reject_run": "Không chạy",
        "allow_upload": "Cho tải lên (chỉ lần này)", "reject_upload": "Không tải lên",
        "allow_delete": "Cho xóa (chỉ lần này)", "reject_delete": "Không xóa",
        "allow_cloud_delete": "Cho xóa (chỉ lần này)", "reject_cloud_delete": "Không xóa",
        "allow_push": "Cho xuất bản (chỉ lần này)", "reject_push": "Không xuất bản",
        "allow_connect": "Cho kết nối (chỉ lần này)", "reject_connect": "Không kết nối",
        "allow_edit": "Cho sửa (chỉ lần này)", "reject_edit": "Không sửa",
        "allow_use": "Cho dùng (chỉ lần này)", "reject_use": "Không dùng",
        "allow_other": "Cho phép (chỉ lần này)", "reject_other": "Từ chối",
        "wants_run": "{pane} muốn chạy một lệnh.", "wants_upload": "{pane} muốn tải tệp lên.",
        "wants_delete": "{pane} muốn xóa tệp.", "wants_cloud_delete": "{pane} muốn xóa dữ liệu trên đám mây.",
        "wants_push": "{pane} muốn xuất bản nội dung.", "wants_connect": "{pane} muốn kết nối tới trang web bên ngoài.",
        "wants_edit": "{pane} muốn sửa tệp.", "wants_use": "{pane} muốn dùng {service}.", "wants_other": "{pane} muốn tiếp tục.",
        "dest_url": "Địa chỉ: {v}", "dest_file": "Tệp: {v}", "dest_service": "Dịch vụ: {v}",
        "security_warning": "Cảnh báo bảo mật", "requested_by": "{pane} yêu cầu", "show_full_command": "Xem toàn bộ lệnh",
        "danger": "🔴 Cảnh báo bảo mật: {text}", "warn": "⚠️ {text}",
        "w_upload": "Sẽ gửi tệp trên máy tính của bạn tới trang web bên ngoài",
        "w_secrets": "Sẽ đụng tới nơi lưu mật khẩu và khóa của bạn",
        "w_delete": "Sẽ xóa tệp, đã xóa thì không khôi phục được", "w_git_discard": "Sẽ ghi đè hoặc bỏ mã chưa lưu",
        "w_run_download": "Sẽ chạy chương trình tải từ Internet",
        "w_root": "Sẽ thay đổi máy tính này bằng quyền cao nhất", "w_publish": "Sẽ công khai nội dung ra ngoài",
        "w_cloud_delete": "Sẽ xóa dịch vụ hoặc dữ liệu trên đám mây",
        "w_autorun": "Sẽ thay đổi những gì tự động chạy sau này",
        "w_unknown": "Không thấy được lệnh này thực sự sẽ làm gì; hãy đọc toàn bộ lệnh rồi mới quyết định",
        "w_codex_update": "Sẽ cập nhật Codex trên máy tính này", "w_user_rule": "Khớp với quy tắc chặn bạn đã đặt",
        "w_edit": "Sẽ sửa tệp trong dự án", "w_fetch": "Sẽ kết nối tới trang web bên ngoài",
        "w_tool": "Sẽ giao dữ liệu cho {service}", "w_tool_any": "Sẽ giao dữ liệu cho dịch vụ bên ngoài",
        "note_tainted": "Ô này đã đọc một trang web bên ngoài; yêu cầu này có thể không phải do bạn đưa ra",
    },
}
STRINGS = {lang: {k: unicodedata.normalize("NFC", v) for k, v in words.items()} for lang, words in STRINGS.items()}


def _lang(lang: str) -> str:
    """A Navide UI language for ``lang`` (a locale as the window or chat gives it)."""
    lang = str(lang or "")
    if lang in STRINGS:
        return lang
    base = lang.replace("_", "-").split("-")[0].lower()
    if base == "zh":
        return "zh-TW" if any(t in lang for t in ("TW", "HK", "MO", "Hant")) else "zh-CN"
    return next((code for code in STRINGS if code.split("-")[0] == base), DEFAULT_LANGUAGE)


def text(lang: str, key: str, **kw: Any) -> str:
    return STRINGS[_lang(lang)][key].format(**kw)


# ── reading the dialog ────────────────────────────────────────────────────

_EDGE_RE = re.compile(r"^[\s|\u2500-\u257f]+|[\s|\u2500-\u257f]+$")
_URL_RE = re.compile(r"https?://[^\s'\"<>()\[\]{}`]+", re.IGNORECASE)
_MCP_NAME_RE = re.compile(r"\bmcp__([A-Za-z0-9_-]+?)__[A-Za-z0-9_-]+")
#: Claude Code's box headers (its first line) and what each one asks for.
_CLAUDE_HEADS = {"bash command": "command", "edit file": "edit", "create file": "edit", "write": "edit",
                 "write file": "edit", "update file": "edit", "fetch": "fetch", "tool use": "tool"}
_CODEX_HEAD_RE = re.compile(r"^would you like to (run|make|grant)\b", re.IGNORECASE)
_CODEX_MCP_RE = re.compile(r"^allow (?:the )?[\"“]?([^\s\"”]+)[\"”]? mcp server to run (?:the )?tool\b",
                           re.IGNORECASE)
#: Where a box's body ends: its question, or its menu.
_STOP_RE = re.compile(r"^(?:do you want\b|[❯›>↑↓]?\s*\d+\.\s|press enter\b)", re.IGNORECASE)
#: A row of a CLI's menu ("❯ 1. Yes", "  2. No"); "↑" or "↓" when more rows are out of view past it.
_MENU_ROW_RE = re.compile(r"^[❯›>↑↓]?\s*\d+\.\s")
_EDIT_TARGET_RE = re.compile(r"do you want to (?:make this edit to|create|overwrite|write to) (.+?)\?", re.IGNORECASE)
_TOOL_LINE_RE = re.compile(r"^(.+?)\s+-\s+(.+?)(?:\s*\(MCP\))?$")
_REASON_RE = re.compile(r"^reason:\s*(.+)$", re.IGNORECASE)
_PATH_RE = re.compile(r"^(?:[MADR?]{1,2}\s+)?((?:~|\.{1,2})?/?[\w@.+-]+(?:/[\w@.+-]+)*\.[\w-]+)\b")


def _lines(dialog: str) -> list[str]:
    return [_EDGE_RE.sub("", line) for line in (dialog or "").split("\n")]


def _paragraphs(lines: list[str]) -> list[list[str]]:
    out: list[list[str]] = [[]]
    for line in lines:
        if line:
            out[-1].append(line)
        elif out[-1]:
            out.append([])
    return [p for p in out if p]


def _body(lines: list[str], start: int) -> list[str]:
    body = []
    for line in lines[start + 1:]:
        if _STOP_RE.match(line):
            break
        body.append(line)
    return body


def _prose(line: str) -> bool:
    """A description sentence rather than the end of a command."""
    return bool(re.match(r"^[A-ZÀ-\U0010ffff]", line)) and not re.search(r"[|&;<>$`=\\]", line) and " " in line


#: The most hosts a destination lists when a command names several.
HOSTS_MAX = 5


#: A line break with what a box draws and indents around it, and how far to read on past one.
_FOLDED_RE = re.compile(r"[ \t|\u2500-\u257f]*\n[ \t|\u2500-\u257f]*")
_READ_ON = 1024
#: What of an address names its host, sign-in and port included.
_HOST_RE = re.compile(r"[^/?#]*")
_HOST_NAME_RE = re.compile(r"(?:localhost|[^\s:@]*\.[^\s:@]*)(?::\d*)?", re.IGNORECASE)
#: A host of one name, or the start of a longer one a line break cut.
_ONE_NAME_RE = re.compile(r"[\w-]{1,63}(?::\d{0,5})?")
#: How a token begins, which no host's name does.
_TOKEN_HEAD_RE = re.compile(r"gh[pousr]_|github_pat_|glpat-|xox[abeprs]-|(?:AKIA|ASIA)[0-9A-Z]{2}|AIza"
                            r"|sk-(?:proj-|ant-)?(?=[a-z]*[A-Z0-9])[A-Za-z0-9]{6}")
#: The rest of a sign-in, over as many lines as it was broken into.
_SIGN_IN_GOES_ON_RE = re.compile(r"([^\s@'\"`?#]*(?:\n[^\s@'\"`?#]+)*)\n?@")
_SIGN_IN_ENDS_RE = re.compile(r"[^\s@'\"`/?#]*(?:\n[^\s@'\"`/?#]+)*\n?@")


#: A last query value, or a fragment's, whose name says it is a secret.
_LAST_SECRET_RE = re.compile(r"([?&#;][\w.\[\]-]*(?:token|key|secret|pass\w*|pwd|sig\w*|auth\w*|credential\w*|code)=)[^&#]*$",
                             re.IGNORECASE)


#: The rest of a host's name, and its path: an "@" further on is no sign-in's.
_HOST_ENDS_RE = re.compile(r"\n[\w-]*(?:\.[\w-]+)*\.[a-z]{2,}(?::\d{1,5})?/", re.IGNORECASE)
_VERSION_RE = re.compile(r"v?\d+(?:\.\d+){0,2}(?![\w.])")


def _sign_in_goes_on(said: str, rest: str) -> bool:
    """Whether an "@" in ``rest`` ends a sign-in ``said`` began: not one after
    a "/", as in "/@scope/pkg", or before a version, nor one in a query."""
    m = _SIGN_IN_GOES_ON_RE.match(rest)
    return bool(m) and not _VERSION_RE.match(rest, m.end()) and not re.search(r"[?#]", said) and not (said + m.group(1).replace("\n", "")).endswith("/")


def _whole_or_hidden(text: str, url: re.Match[str]) -> str:
    """``url`` as ``text`` has it, or without what a line break cut in it that
    may be a password or a key: read by itself, a piece of one is not like
    one. A sign-in leaves the scheme alone, a query value its name."""
    said = url.group(0)
    rest = _FOLDED_RE.sub("\n", text[url.end():url.end() + _READ_ON])
    if not re.match(r"\n[^\n]", rest):
        return said  # it ends here
    start = said.index("://") + 3
    host = _HOST_RE.match(said, start).group(0)
    named = _HOST_NAME_RE.fullmatch(host)
    if "@" in host:  # the sign-in is whole
        return _LAST_SECRET_RE.sub(rf"\1{REDACTED}", said)
    if start + len(host) < len(said):  # past its host: a password may have a "/"
        port = re.fullmatch(r"[^:]*(?::\d*)?", host)
        cut = not named and (not port or _sign_in_goes_on(said, rest))
    else:
        # One name is a host's, or its start, when no "@" comes after it and it does not look like a key.
        name = host.partition(":")[0]
        key = _TOKEN_HEAD_RE.match(name) or (
            len(name) >= 16 and re.search(r"\d", name) and re.search(r"[a-z]", name, re.IGNORECASE))
        one = _ONE_NAME_RE.fullmatch(host) and not key and (
            ":" not in host and _HOST_ENDS_RE.match(rest) or not _sign_in_goes_on(said, rest))
        cut = _SIGN_IN_ENDS_RE.match(rest) or not (named or one)
    return said[:start] + REDACTED if cut else _LAST_SECRET_RE.sub(rf"\1{REDACTED}", said)


def _url(text: str, only: str = "", *, masked: bool = True) -> str:
    """The one place ``text`` reaches: its URL when every URL in it is on one
    host, else every distinct host, comma-separated (so no single host can be
    named as where the command goes). ``only``: what a line must begin with for
    a URL on it to count; the other lines tell what a URL was broken into."""
    urls = [(_whole_or_hidden(text, m) if masked else m.group(0)).rstrip(".,;:") for m in _URL_RE.finditer(text or "")
            if text.startswith(only, text.rfind("\n", 0, m.start()) + 1)]
    hosts = list(dict.fromkeys(urlparse(u).hostname or u for u in urls))
    if len(hosts) <= 1:
        return urls[0] if urls else ""
    return ", ".join(hosts[:HOSTS_MAX]) + (", …" if len(hosts) > HOSTS_MAX else "")


def _set_apart(body: list[str]) -> str:
    """The box's closing sentence when the layout sets it apart: a single
    line, after a blank line, under the rest. Shown as the reason only; it
    stays in the command block like every other line ("" if none)."""
    paras = _paragraphs(body)
    if len(paras) >= 2 and len(paras[-1]) == 1 and _prose(paras[-1][0]):
        return paras[-1][0]
    return ""


def _trim(lines: list[str]) -> list[str]:
    """``lines`` without the blank lines at either end."""
    start = next((i for i, line in enumerate(lines) if line), len(lines))
    end = len(lines) - next((i for i, line in enumerate(reversed(lines)) if line), len(lines))
    return lines[start:end]


def parse(dialog: str, agent_key: str = "", *, masked: bool = True) -> dict[str, Any]:
    """``{action, destination, reason, block}`` read off a CLI's permission box.
    ``block`` is the whole command block the box shows: every line between
    Claude's header and its question (a description included), every line of
    Codex's box but its labelled reason line; or None when the box is not one
    this reads (a vendor not parsed here, or no box header it knows): a card
    is never made from a box whose command it cannot tell apart."""
    lines = _lines(dialog)
    found: dict[str, Any] = {"action": "other", "destination": "", "reason": "", "block": None}
    if agent_key in ("", "claude"):
        head = next((i for i, line in enumerate(lines) if line.lower() in _CLAUDE_HEADS), -1)
        if head >= 0:
            action = _CLAUDE_HEADS[lines[head].lower()]
            body = _trim(_body(lines, head))
            first = _paragraphs(body)[0] if body else []
            found["action"] = action
            # Every line between the header and the question is the command block:
            # nothing is left out of it by how it reads.
            block = body
            found["reason"] = _set_apart(body)
            if action in ("command", "fetch"):
                found["destination"] = _url("\n".join(block), masked=masked)
            elif action == "tool":
                m = _MCP_NAME_RE.search(dialog) or (_TOOL_LINE_RE.match(first[0]) if first else None)
                found["destination"] = m.group(1).strip() if m else ""
            else:
                m = _EDIT_TARGET_RE.search(" ".join(lines))
                path = m.group(1).strip() if m else next((line for line in first if _PATH_RE.match(line)), "")
                found["destination"] = path
            found["block"] = "\n".join(block) if block else None
            return found
    if agent_key in ("", "codex"):
        for i, line in enumerate(lines):
            mcp = _CODEX_MCP_RE.match(line)
            m = _CODEX_HEAD_RE.match(line)
            if not (m or mcp):
                continue
            body = _trim(_body(lines, i))
            # Codex renders its reason first, on one line labelled "Reason:": only that
            # line, at that place, is left out; a "Reason:" anywhere else is the command's.
            said = _REASON_RE.match(body[0]) if body else None
            found["reason"] = said.group(1) if said else ""
            block = _trim(body[1:] if said else body)
            found["block"] = "\n".join(block) if block else None
            if mcp:
                found["action"], found["destination"] = "tool", mcp.group(1)
            elif m.group(1).lower() == "run":
                found["action"] = "command"
                cmd = any(b.startswith("$") for b in body)
                found["destination"] = _url("\n".join(body if cmd else block), "$" if cmd else "", masked=masked)
            elif m.group(1).lower() == "make":
                found["action"] = "edit"
                found["destination"] = next((p.group(1) for p in map(_PATH_RE.match, body)
                                             if p and not _REASON_RE.match(p.string)), "")
            return found
    return found


# ── the card ─────────────────────────────────────────────────────────────


def _rule_sentence(rule_id: str, level: str, lang: str) -> str:
    from . import relay

    words = relay.rule_text(rule_id, lang)
    if words:
        return words
    line = relay.text(lang, "risk_critical" if level == "critical" else "risk_high", what="")
    return re.sub(r"^\W+\s*", "", line).rstrip("：:  ")


def _warning(*, kind_level: str, top_rule: str, codex_update: bool, blocked: bool, action: str,
             service: str, lang: str) -> dict[str, str]:
    from . import relay

    def make(key: str, words: str) -> dict[str, str]:
        return {"key": key, "tone": TONES[key], "text": words}

    if codex_update:
        return make("codex_update", text(lang, "w_codex_update"))
    if kind_level in ("critical", "high"):
        if top_rule.startswith("user-deny:"):
            return make("user_rule", relay.text(lang, "risk_user_deny_blocked") if blocked
                        else text(lang, "w_user_rule"))
        key = RULE_WARNING.get(top_rule, "")
        if key:
            return make(key, text(lang, f"w_{key}"))
        return make("rule", _rule_sentence(top_rule, kind_level, lang))
    if kind_level == "unknown":
        return make("unknown", text(lang, "w_unknown"))
    if action == "edit":
        return make("edit", text(lang, "w_edit"))
    if action == "fetch":
        return make("fetch", text(lang, "w_fetch"))
    if action == "tool":
        return make("tool", text(lang, "w_tool", service=service) if service else text(lang, "w_tool_any"))
    return {"key": "", "tone": "", "text": ""}


_MARKER_HEAD_RE = re.compile(r"^[\W_]+")


@functools.lru_cache(maxsize=1)
def _marker_words() -> tuple[str, ...]:
    """The words Navide's own warning and notice lines open with, in every
    language: a reason that starts with one is imitating them."""
    from .. import change_gate_text
    from . import relay

    found = set()
    heads = [text(code, "security_warning") for code in STRINGS]
    heads += [v for words in relay.STRINGS.values() for k, v in words.items()
              if k.startswith("risk_") or k in ("prompt_head", "tainted", "cut")]
    heads += [change_gate_text.s("window_notice_title", code) for code in STRINGS]
    for head in heads:
        word = _MARKER_HEAD_RE.sub("", head.split("{", 1)[0]).rstrip(" ：:（(")
        if word:
            found.add(word.casefold())
    return tuple(sorted(found, key=len, reverse=True))


def _unmarked(reason: str) -> str:
    """``reason`` (the CLI's words) without leading emoji, symbols or words
    that copy Navide's own warning and notice lines."""
    words = _marker_words()
    while True:
        rest = _MARKER_HEAD_RE.sub("", reason)
        word = next((w for w in words if rest.casefold().startswith(w)), "")
        rest = rest[len(word):]
        if rest == reason:
            return reason
        reason = rest


def lead_line(card: dict[str, Any]) -> str:
    """The card's lead as a chat line: the CLI's reason quoted as the box is
    (it is the CLI's words, not ours), else our own 「{pane} 想…」."""
    reason = str(card.get("reason") or "")
    return f"│ {reason}" if reason else str(card.get("lead") or "")


def _title_value(value: str) -> str:
    """A dialog value (host, file name, service) for the middle of a title:
    cleaned as a pane name is, and a long one shortened in the middle."""
    flat = _plain(value, None)
    if len(flat) <= TITLE_VALUE_MAX:
        return flat
    half = (TITLE_VALUE_MAX - 1) // 2
    return flat[:half] + "\u2026" + flat[-(TITLE_VALUE_MAX - 1 - half):]


def _shown(text: str) -> str:
    """Dialog text for a card as is, but for control and format characters; line breaks kept."""
    return "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp") or ch == "\n")


def _plain(value: str, limit: int | None) -> str:
    from ..change_gate_text import clean

    return clean(value, limit).replace("*", "")


def describe(prompt_text: str, command: str, agent_key: str, decision: Any, kind: str, lang: str, *,
             masked: bool, pane: str = "", cut: bool = False, options: list[str] | tuple[str, ...] = (),
             scopes: list[str | None] | tuple[str | None, ...] = (), blocked: bool = False) -> dict[str, Any]:
    """The card fields for a pane's awaiting prompt (see the module docstring).
    ``decision`` is Guard's verdict on it (None: none was made); ``cut``: the
    start of the box was off the screen; ``blocked``: a block rule of the
    user's keeps the chat from allowing it. ``options`` / ``scopes``: the
    CLI's menu rows and how long each lasts (relay.option_scopes). ``masked``:
    a password a line break cut in the destination is left out, and a key the
    cut of a more_options label would split; every caller
    says which it wants (a chat goes by Guard's switch, the computer never masks, a phone masks by its own rules)."""
    from . import relay

    code = _lang(lang)
    if kind != "permission":
        return {"subject": command or prompt_text, "action": "other", "destination": "", "reason": "", "lead": "",
                "warning": {"key": "", "tone": "", "text": ""}, "destructive": False, "notes": [], "title": "",
                "more_options": [],
                "allow_label": relay.text(code, "allow"), "reject_label": relay.text(code, "deny")}
    dialog = command or prompt_text
    found = parse(dialog, agent_key, masked=masked)
    if not found["block"]:
        return {}  # no command block told apart: no card (the chat shows the box as it is)
    shown = _trim(_lines(dialog))
    subject_lines = found["block"].split("\n")
    at = 0
    for line in subject_lines:
        if line not in shown[at:]:
            return {}  # the block must be the dialog's own lines, in order
        at = shown.index(line, at) + 1
    # The dialog ends where its menu starts: the rows are the card's buttons,
    # and what follows them is the terminal's, not the CLI's question. The menu
    # is the LAST run of rows after the block, so a numbered line between the
    # block and the menu (a description, say) is never cut away.
    last = next((i for i in range(len(shown) - 1, at - 1, -1) if _MENU_ROW_RE.match(shown[i])), None)
    if last is not None:
        while last > at and _MENU_ROW_RE.match(shown[last - 1]):
            last -= 1
        shown = _trim(shown[:last])
    action = found["action"]
    destination = _plain(found["destination"], DESTINATION_MAX)
    reason = _unmarked(_plain(found["reason"], REASON_MAX))
    level = str(getattr(decision, "level", "") or "normal")
    if not dialog.strip() or (cut and level == "normal"):
        level = "unknown"
    service = destination if action == "tool" else ""
    codex_update = agent_key == "codex" and any(str(o).lower().startswith("update now") for o in options)
    warning = _warning(kind_level=level, top_rule=str(getattr(decision, "top_rule", "") or ""),
                       codex_update=codex_update, blocked=blocked, action=action, service=service, lang=code)
    verb = _VERB_BY_KEY.get(warning["key"]) or _VERB_BY_ACTION[action]
    if verb == "use" and not service:
        verb = "other"
    who = _plain(pane, 60) or text(code, "pane")
    host = (urlparse(destination).hostname or "") if destination.lower().startswith(("http://", "https://")) else ""
    if verb in ("upload", "connect") and host:
        title = text(code, f"title_{verb}_to", pane=who, host=_title_value(host))
    elif verb == "edit" and destination:
        title = text(code, "title_edit_file", pane=who,
                     file=_title_value(destination.replace("\\", "/").rsplit("/", 1)[-1]))
    else:
        title = text(code, f"title_{verb}", pane=who, service=_title_value(service))
    lead = reason or text(code, f"wants_{verb}", pane=who, service=_title_value(service))
    if not _plain(pane, 60) and code in ("zh-TW", "zh-CN"):
        # "這個分格" is CJK itself: no spaces around it, as around a Latin pane name.
        title, lead = (t.replace(f" {who} ", who).replace(f"{who} ", who) for t in (title, lead))
    notes = []
    if bool(getattr(decision, "tainted", False)):
        notes.append(text(code, "note_tainted"))
    if cut:
        notes.append(relay.text(code, "cut"))
    return {
        "subject": _shown(found["block"]),
        "dialog": _shown("\n".join(shown)),
        "action": action, "destination": destination, "reason": reason,
        "lead": lead,
        "warning": warning, "destructive": warning["key"] in DESTRUCTIVE_KEYS, "notes": notes, "title": title,
        "more_options": more_options(options, scopes, code, masked=masked),
        "allow_label": text(code, f"allow_{verb}"), "reject_label": text(code, f"reject_{verb}"),
    }


def more_options(options: list[str] | tuple[str, ...], scopes: list[str | None] | tuple[str | None, ...],
                 lang: str, *, masked: bool) -> list[dict[str, Any]]:
    """What 更多選項 holds: every menu row besides the allow (row 1) and the
    refusal, by number (the same answer as pressing it on the computer), each
    named as its chat button is."""
    from . import relay

    request = relay.RelayRequest("", "", "permission", [str(o) for o in options], None,  # type: ignore[arg-type]
                                 scopes=list(scopes), direct=True)
    return [{"option": n, "label": relay.row_label(request, n, _lang(lang), masked=masked),
             "permanent": relay.permanent_row(request, n)} for n in relay.more_rows(request)]


def destination_line(card: dict[str, Any], lang: str) -> str:
    """The card's destination on its own line, labelled by what it is; "" for none."""
    dest = str(card.get("destination") or "")
    if not dest:
        return ""
    if card.get("action") == "tool":
        key = "dest_service"
    elif card.get("action") == "edit":
        key = "dest_file"
    else:
        key = "dest_url"
    return text(lang, key, v=dest)


def warning_line(card: dict[str, Any], lang: str) -> str:
    """The card's warning as a chat line: red for danger, ⚠️ for warn, plain for info."""
    warning = card.get("warning") or {}
    words = str(warning.get("text") or "")
    if not words:
        return ""
    tone = warning.get("tone")
    return text(lang, tone, text=words) if tone in ("danger", "warn") else words


_BOX_EDGE_RE = re.compile(r"^[\s\u2500-\u257f]+|[\s\u2500-\u257f]+$")


def _flat(text: str) -> str:
    """``text`` as one line to compare by: each line without the box-drawing
    borders and padding at its ends (│ ╭ ╮ ╰ ╯ ─ …), then whitespace collapsed."""
    lines = (_BOX_EDGE_RE.sub("", line) for line in (text or "").splitlines())
    return " ".join(" ".join(lines).split())


async def pane_card(pane_id: str, lang: str, subject: str | None = None) -> dict[str, Any] | None:
    """The card for ``pane_id``'s awaiting permission prompt as the computer shows
    it, or None (no such pane, or it waits on no permission prompt). Guard grades
    it without recording anything; no chat hears of it. Given ``subject`` (the
    window's own heading of the prompt), the card is for that prompt only: None
    unless the card's ``dialog`` contains it (borders and whitespace aside).
    The card's ``subject`` stays the backend's block."""
    from .. import channels
    from . import relay
    from .base import Location

    manager = channels.get_manager()
    seams = manager._seams if manager is not None else channels.default_seams()
    try:
        info = await seams.awaiting_info(pane_id)
    except Exception:  # noqa: BLE001 — no window to ask: nothing to show
        return None
    options = [str(o) for o in info.get("options") or []]
    agent = str(info.get("agent") or "")
    if not options or relay.prompt_kind(agent, options) != "permission":
        return None
    request = relay.RelayRequest("", pane_id, "permission", options, Location("", "", ""),
                                 prompt=str(info.get("prompt") or ""), agent_key=agent)
    request.command = str(info.get("command") or "")
    request.cut = bool(info.get("command_cut"))
    try:
        workspace = seams.pane_workspace(pane_id)
    except Exception:  # noqa: BLE001
        workspace = ""
    decision = relay.screen_approval(pane_id, relay.screened_text(request), workspace, record=False,
                                     source="relay_dm")
    pane = next((str(p.get("name") or "") for p in seams.pane_directory()
                 if str(p.get("pane_id") or "") == pane_id), "")
    card = describe(request.prompt, request.command, agent, decision, "permission", lang, masked=False, pane=pane,
                    cut=request.cut, options=options,
                    scopes=relay.option_scopes(info.get("option_scopes"), options))
    if not card or (subject is not None and _flat(subject) not in _flat(card["dialog"])):
        return None
    return card
