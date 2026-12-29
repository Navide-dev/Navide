"""Chat wording for the change gate: the summary after an instruction was
carried out and the confirmation card. Only what the user needs to read."""

from __future__ import annotations

import json
import re
import string
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable

#: How many item names a summary lists before it says "and N more".
LIST_MAX = 30
#: What the user replies, in the chat a card went to, to have it sent again
#: (casefolded): every language's ``resend_word``, set once the locale files
#: are loaded at the end of this module.
RESEND_WORDS: frozenset[str] = frozenset({"重送", "resend"})
#: What a cut line goes on with: indented as a detail line is.
CONTINUED_INDENT = "  "

#: Kinds from the older request registries (gate_bridge): what the summary
#: says once done, and a line the user must know first.
_AREA_VERBS = {
    # guard_rules_change: the changes that loosen Guard (mcp_server/guard_tools.py).
    "guard_allow.rules.add": {"zh-TW": "已新增 Guard 允許規則", "en": "Added Guard allow rules"},
    "guard_allow.rules.remove": {"zh-TW": "已移除 Guard 封鎖規則", "en": "Removed Guard deny rules"},
    "guard_allow.terminal.set_category": {"zh-TW": "已關閉終端機指令檢查", "en": "Turned off terminal command checks"},
    "guard_allow.add_pattern": {"zh-TW": "已新增終端機允許指令", "en": "Added terminal allow patterns"},
    "guard_allow.remove_pattern": {"zh-TW": "已移除終端機封鎖指令", "en": "Removed terminal block patterns"},
    "guard_allow.add_exemption": {"zh-TW": "已新增終端機例外", "en": "Added terminal exemptions"},
    "guard_allow.builtin.set_level": {"zh-TW": "已調低 Guard 內建規則等級", "en": "Lowered built-in Guard rules"},
    "guard_allow.branches.remove": {"zh-TW": "已移除受保護分支", "en": "Removed protected branches"},
    "channel_bot.remove": {"zh-TW": "即將刪除機器人", "en": "Removing bot"},
    "channel.bind": {"zh-TW": "已綁定聊天室", "en": "Bound chat"},
    "channel.bind_group": {"zh-TW": "已綁定群組聊天室", "en": "Bound group chat"},
    "channel.bind_new_chat": {"zh-TW": "已綁定聊天室", "en": "Bound chat"},
    "skill.install": {"zh-TW": "已安裝技能", "en": "Installed skill"},
    "skill.delivery": {"zh-TW": "已把技能提供給更多 CLI", "en": "Gave skill to more CLIs"},
    # A plugin change is summed up once a main window has carried it out.
    "plugin.install": {"zh-TW": "已安裝外掛", "en": "Installed plugin"},
    "plugin.update": {"zh-TW": "已更新外掛", "en": "Updated plugin"},
    "plugin.rollback": {"zh-TW": "已把外掛退回舊版", "en": "Rolled plugin back"},
    "plugin.remove": {"zh-TW": "已移除外掛，保留資料", "en": "Removed plugin, keeping its data"},
    "plugin.purge": {"zh-TW": "已移除外掛，並刪除資料", "en": "Removed plugin and deleted its data"},
    "plugin.enable": {"zh-TW": "已啟用外掛", "en": "Turned plugin on"},
    "plugin.disable": {"zh-TW": "已停用外掛", "en": "Turned plugin off"},
    "plugin.install_file": {"zh-TW": "已從本機檔案安裝外掛", "en": "Installed plugin from a local file"},
    "plugin.workspace_write": {"zh-TW": "已允許外掛修改工作區的檔案", "en": "Allowed plugin to change files in a workspace"},
    "device.approve_access": {"zh-TW": "已允許其他裝置操作分格", "en": "Allowed another device to operate a pane"},
    "device.confirm_pairing": {"zh-TW": "已確認配對", "en": "Confirmed a pairing"},
    "device.block": {"zh-TW": "已封鎖裝置", "en": "Blocked device"},
    "device.unblock": {"zh-TW": "已解除封鎖裝置", "en": "Unblocked device"},
    "device.unpair": {"zh-TW": "已取消配對裝置", "en": "Unpaired device"},
    "device.defer": {"zh-TW": "已暫不處理裝置", "en": "Set device aside"},
    "device.rebuild_trust": {"zh-TW": "已重建信任紀錄", "en": "Rebuilt the trust record"},
    "account.sign_in": {"zh-TW": "已開啟帳號登入", "en": "Opened an account sign-in"},
    "plugin.agent_write": {"zh-TW": "已允許 agent 使用會修改檔案的工具", "en": "Allowed agents to use a tool that changes files"},
    "plugin.backend_run": {"zh-TW": "已允許外掛執行背景程式", "en": "Allowed plugin to run its backend"},
    "plugin.web_port": {"zh-TW": "已允許外掛操作網頁", "en": "Allowed plugin to operate web pages"},
    "plugin.browser_write": {"zh-TW": "已允許 agent 使用會操作網頁的工具", "en": "Allowed agents to use a tool that operates web pages"},
    "plugin.web_credential_use": {"zh-TW": "已把存好的帳密填進網站", "en": "Filled in saved sign-in details on a site"},
    "plugin.web_credential_use_high": {"zh-TW": "已把存好的帳密填進網站",
                                       "en": "Filled in saved sign-in details on a site"},
    "plugin.web_credential_enter": {"zh-TW": "請到電腦上的視窗輸入帳號密碼", "en": "Enter the sign-in details in the window on the computer"},
    "plugin.git_account_add": {"zh-TW": "已允許外掛新增 Git 帳號", "en": "Allowed plugin to add a Git account"},
    "plugin.git_account_bind": {"zh-TW": "已允許外掛綁定 Git 帳號", "en": "Allowed plugin to bind a Git account"},
    "plugin.git_account_use": {"zh-TW": "已允許外掛使用 Git 帳號", "en": "Allowed plugin to use a Git account"},
    "plugin.issue_dispatch": {"zh-TW": "已允許外掛把 issue 交給 agent", "en": "Allowed plugin to hand an issue to an agent"},
    "plugin.issue_spawn": {"zh-TW": "已允許外掛為 issue 開新的 agent 分格", "en": "Allowed plugin to open an agent pane for an issue"},
    "plugin.share_publish": {"zh-TW": "已允許外掛發佈文件到 Navide Cloud", "en": "Allowed plugin to publish a document to Navide Cloud"},
    "plugin.share_chat": {"zh-TW": "已允許外掛把連結貼到聊天", "en": "Allowed plugin to post a link to a chat"},
    "plugin.keybindings": {"zh-TW": "已允許外掛新增快捷鍵", "en": "Allowed plugin to add shortcuts"},
    "plugin.send_to_pane": {"zh-TW": "已允許外掛把文字送進分格", "en": "Allowed plugin to send text to a pane"},
    "plugin.open_panes": {"zh-TW": "已允許外掛開啟分格", "en": "Allowed plugin to open panes"},
    "plugin.group_members": {"zh-TW": "已允許外掛把分格加進群組對話",
                             "en": "Allowed plugin to add panes to a group chat"},
    "plugin.action_confirm": {"zh-TW": "已確認外掛要執行的動作", "en": "Confirmed the plugin's actions"},
    "setting.set": {"zh-TW": "已修改設定", "en": "Changed setting"},
    "pairing.remove": {"zh-TW": "即將從允許名單移除", "en": "Removing from the allowed list"},
    "pairing.approve": {"zh-TW": "已加入允許名單", "en": "Added to the allowed list"},
    "developer.sign_in": {"zh-TW": "已開始登入 Navide 市集", "en": "Started signing in to the Navide Marketplace"},
    "developer_key.register": {"zh-TW": "已登錄發布外掛用的金鑰", "en": "Registered the key for publishing plugins"},
    "developer.apply": {"zh-TW": "已送出 Navide 市集開發者申請", "en": "Sent the Navide Marketplace developer application"},
    "developer_member.add": {"zh-TW": "已新增發行者成員", "en": "Added publisher member"},
    "developer_member.remove": {"zh-TW": "已移除發行者成員", "en": "Removed publisher member"},
    "plugin_version.yank": {"zh-TW": "已下架外掛版本", "en": "Yanked plugin version"},
    "plugin_version.publish": {"zh-TW": "已送出外掛版本審查", "en": "Sent plugin version for review"},
    "plugin_version.publish_changed": {"zh-TW": "已送出外掛版本審查", "en": "Sent plugin version for review"},
}
#: Deletions there is no getting back: every card for one says so.
IRREVERSIBLE_DELETES = frozenset({
    "channel_bot.remove", "pairing.remove", "developer_member.remove", "plugin.remove", "plugin.purge",
    "share.purge", "plan_note.delete", "plan_todo.delete",
})
#: What the notice of a change made with Guard off says cannot be undone.
CANNOT_UNDO = IRREVERSIBLE_DELETES | {
    "account.delete", "device.rebuild_trust", "device.unpair", "group_chat.delete", "plugin_version.yank",
    "share.revoke", "share.rekey", "webhook.rotate", "testplace.code_revoke",
}
_NOTES = {
    "developer.sign_in": {
        "zh-TW": "會用這台電腦上的 Navide Cloud 帳號完成登入。",
        "en": "Navide signs in with the Navide Cloud account on this computer.",
    },
    "developer.apply": {
        "zh-TW": "這些資料會送到 Navide Cloud 的開發者審核。按「執行」即表示同意 Navide 市集開發者條款。",
        "en": "These details go to Navide Cloud's developer review. "
              "Going ahead agrees to the Navide Marketplace developer terms.",
    },
    "developer_key.register": {
        "zh-TW": "這把金鑰能以你的名義發布外掛。",
        "en": "This key can publish plugins in your name.",
    },
    "developer_member.add": {
        "zh-TW": "對方可以用這個發行者身分發布外掛。",
        "en": "They can publish plugins under this publisher.",
    },
    "developer_member.remove": {
        "zh-TW": "移除後，對方的發布權限立即失效。",
        "en": "Once removed, their right to publish ends at once.",
    },
    "plugin_version.publish": {
        "zh-TW": "會在這台電腦簽章後上傳，Navide 市集審查通過才會公開。",
        "en": "Navide signs it on this computer and uploads it; it is listed once the Navide Marketplace approves it.",
    },
    "plugin_version.publish_changed": {
        "zh-TW": "會在這台電腦簽章後上傳，Navide 市集審查通過才會公開。",
        "en": "Navide signs it on this computer and uploads it; it is listed once the Navide Marketplace approves it.",
    },
    "plugin_version.yank": {
        "zh-TW": "下架後，新的安裝都拿不到這個版本。",
        "en": "Once yanked, new installs can no longer get this version.",
    },
    "device.unpair": {
        "zh-TW": "取消後，這台裝置要重新配對才能再連線；封鎖不受影響。這些做了不能復原。",
        "en": "Once unpaired, the device has to be paired again to connect; a block stays. This can't be undone.",
    },
    "device.block": {
        "zh-TW": "封鎖後，這台裝置的所有要求都會被拒絕，等待中的要求也會清掉。",
        "en": "Once blocked, everything it asks is refused and its waiting requests are cleared.",
    },
    "device.unblock": {
        "zh-TW": "解除封鎖不會給它任何權限，它的要求照規則判斷，預設拒絕。",
        "en": "Unblocking grants nothing: what it asks goes by the rules, which refuse by default.",
    },
    "device.defer": {
        "zh-TW": "這台裝置能使用的範圍不變，只是它下次連線前不會再問你。",
        "en": "What the device may reach does not change; you are not asked again until it gets in touch.",
    },
    "device.rebuild_trust": {
        "zh-TW": "這台電腦上的配對會全部清除，每台裝置都要重新配對。這些做了不能復原。",
        "en": "Every pairing on this computer is cleared, and each device is paired again. This can't be undone.",
    },
    "account.sign_in": {
        "zh-TW": "允許後會在電腦上開啟登入分格，登入要在電腦的瀏覽器完成。",
        "en": "Allow opens a sign-in pane on the computer; you finish signing in in its browser.",
    },
    "plugin.browser_write": {
        "zh-TW": "這是 agent 自己提出的，不是你下的指令。這個工具會操作網頁（點擊、輸入、送出）。允許後，"
                 "這個版本在這個工作區不會再問；外掛更新或要求新權限時會再問。可以在設定裡收回。",
        "en": "An agent asked for this, not you. This tool operates web pages (clicks, types, submits). Once "
              "allowed, this version is not asked again for this workspace; you are asked again after an update "
              "or a new permission. You can take it back in Settings.",
    },
    "plugin.web_credential_use": {
        "zh-TW": "這是 agent 自己提出的。允許後會把你存在這台電腦的帳密填進這個網站，密碼不會出現在這裡。",
        "en": "An agent asked for this. Once allowed, the sign-in details you saved on this computer are "
              "filled in on this site; the password is never shown here.",
    },
    "plugin.web_credential_use_high": {
        "zh-TW": "這是 agent 自己提出的。允許後會把你存在這台電腦的帳密填進這個網站，密碼不會出現在這裡。"
                 "這是高風險的登入，確認時會要求 Touch ID 或系統密碼。",
        "en": "An agent asked for this. Once allowed, the sign-in details you saved on this computer are "
              "filled in on this site; the password is never shown here. This is a high-risk sign-in: "
              "confirming asks for Touch ID or your system password.",
    },
    "plugin.web_credential_enter": {
        "zh-TW": "請到電腦上的視窗輸入帳號密碼，這裡不能輸入。按「執行」表示你會到電腦輸入；按「不要」會關掉那個視窗。",
        "en": "Enter the sign-in details in the window on the computer; they can't be typed here. Go ahead "
              "means you'll enter them there; Don't closes that window.",
    },
    "plugin.web_port": {
        "zh-TW": "你的回答會記下來，之後不會再問；可以在設定裡更改。",
        "en": "Your answer is kept and not asked again; you can change it in Settings.",
    },
    "plugin.backend_run": {
        "zh-TW": "按「不要」之後這個版本不會再問；要改可以到設定裡允許。",
        "en": "Once you say no, this version is not asked again; you can allow it in Settings.",
    },
    "plugin.workspace_write": {
        "zh-TW": "允許後，這個外掛在這個工作區改檔案不會再問。可以在設定裡收回。",
        "en": "Once allowed, it is not asked again for this workspace. You can take it back in Settings.",
    },
    "plugin.agent_write": {
        "zh-TW": "這是 agent 自己提出的，不是你下的指令。允許後，這個版本在這個工作區不會再問；"
                 "外掛更新或要求新權限時會再問。可以在設定裡收回。",
        "en": "An agent asked for this, not you. Once allowed, this version is not asked again for this "
              "workspace; you are asked again after an update or a new permission. You can take it back in Settings.",
    },
    **{kind: {"zh-TW": "金鑰不會顯示在這裡，請到 Webhook 設定頁更換金鑰後查看。",
              "en": "The key is not shown here: replace it on the Webhooks settings page to see it."}
       for kind in ("webhook.create", "webhook.create_unguarded", "webhook.rotate")},
    "app_update.install": {"zh-TW": "安裝後 Navide 會重新啟動，所有分格都會中斷。",
                           "en": "Navide restarts to install: every pane is interrupted."},
    "channel.bind_group": {
        "zh-TW": "綁定後，群組裡的每個人都看得到這個分格的回覆。",
        "en": "Once bound, everyone in the group reads what the pane says.",
    },
    "channel.bind_new_chat": {
        "zh-TW": "這個聊天室還沒有人被允許；綁定後，在這裡說話的人都看得到分格的回覆。",
        "en": "Nobody in this chat has been let in yet; once bound, whoever writes here reads what the pane says.",
    },
    "pairing.approve": {
        "zh-TW": "允許後，對方可以透過這個機器人，對你綁定的分格下指令。",
        "en": "Once allowed, they can give commands through this bot to the panes you bind.",
    },
    "pane.wake_elsewhere": {
        "zh-TW": "這段對話已經在另一個視窗開著，喚醒後兩邊會接著同一段對話。",
        "en": "This conversation is already open in another window; once woken, both continue the same conversation.",
    },
    "pane.wake_key_unclear": {
        "zh-TW": "無法確認這把金鑰是否屬於這個分格。",
        "en": "Navide cannot confirm this key belongs to this pane.",
    },
    "pane.new_conversation": {
        "zh-TW": "會開新對話，原本的對話脈絡不會帶過去。",
        "en": "This starts a new conversation; the current conversation's context is not carried over.",
    },
    "account.switch": {
        "zh-TW": "這台電腦上的登入在上次儲存後變過，Navide 無法確認是不是同一個帳號。確定沒有改登入其他帳號再執行。",
        "en": "The sign-in on this computer changed since it was last saved, and Navide cannot tell whether it is "
              "the same account. Go ahead only if nobody signed in to another account.",
    },
    "pairing.remove": {
        "zh-TW": "移除後，這個人無法再透過機器人下指令。",
        "en": "Once removed, this person can no longer give commands through the bot.",
    },
    "channel_bot.remove": {
        "zh-TW": "刪除後，這個機器人所在的聊天室都會斷線，之後不會再收到訊息。",
        "en": "Once it is removed, every chat with this bot is disconnected and gets no more messages.",
    },
    "plugin.install": {
        "zh-TW": "按「執行」就等於同意上面列出的權限，簽章驗證通過後就會安裝。",
        "en": "Going ahead agrees to the permissions above; it is installed once its signature checks out.",
    },
    "plugin.update": {
        "zh-TW": "按「執行」就等於同意上面列出的權限，簽章驗證通過後就會更新。",
        "en": "Going ahead agrees to the permissions above; it is updated once its signature checks out.",
    },
    "plugin.purge": {
        "zh-TW": "按「執行」就會移除外掛並刪除它的資料。外掛的金鑰會保留。",
        "en": "Going ahead removes the plugin and deletes its data. The plugin's secrets are kept.",
    },
    "plugin.rollback": {
        "zh-TW": "按「執行」就等於同意上面列出的權限，接著就會退回舊版。",
        "en": "Going ahead agrees to the permissions above and rolls it back.",
    },
    "plugin.install_file": {
        "zh-TW": "本機檔案，沒有經過 Navide 市集審查。按「執行」就等於同意上面列出的權限，接著就會安裝。",
        "en": "A local file, not reviewed by the Navide Marketplace. Going ahead agrees to the permissions above "
              "and installs it.",
    },
    "plugin.group_members": {
        "zh-TW": "加入後，外掛會在群組對話裡對這些分格發言，也能私下交代事情給它們。",
        "en": "Once they join, the plugin talks to these panes in the group chat and can give them private "
              "instructions.",
    },
    "plugin.action_confirm": {
        "zh-TW": "一分鐘內沒有回答就不會執行。",
        "en": "Nothing happens if you don't answer within a minute.",
    },
}

#: Notes that only hold before the change is made: on the card, never in the summary.
_CARD_ONLY_NOTES = frozenset({"plugin.install", "plugin.update", "plugin.install_file", "plugin.rollback",
                              "plugin.purge", "plugin.web_credential_use", "plugin.web_credential_enter",
                              "plugin.web_credential_use_high", "plugin.action_confirm",
                              "plugin.group_members"})

#: A plugin change a main window could not carry out: what the chat is told.
_AREA_FAILED = {
    "plugin.install": {"zh-TW": "沒能安裝外掛", "en": "Could not install plugin"},
    "plugin.update": {"zh-TW": "沒能更新外掛", "en": "Could not update plugin"},
    "plugin.rollback": {"zh-TW": "沒能把外掛退回舊版", "en": "Could not roll plugin back"},
    "plugin.remove": {"zh-TW": "沒能移除外掛", "en": "Could not remove plugin"},
    "plugin.purge": {"zh-TW": "沒能移除外掛", "en": "Could not remove plugin"},
    "plugin.enable": {"zh-TW": "沒能啟用外掛", "en": "Could not turn plugin on"},
    "plugin.disable": {"zh-TW": "沒能停用外掛", "en": "Could not turn plugin off"},
    "plugin.install_file": {"zh-TW": "沒能從本機檔案安裝外掛", "en": "Could not install plugin from a local file"},
}
#: Why, in the words the window's own notice uses (plugin-request.auto.reason).
_FAILURE_REASONS = {
    "zh-TW": {
        "cancelled": "你在 Navide 取消了", "interrupted": "Navide 在完成前關閉了",
        "consent-required": "要退回的舊版需要你在 Navide 重新同意",
        "version-gone": "保留的舊版已經不是你同意的那一版", "incomplete": "請求缺少必要的資料",
        "download-failed": "下載失敗，請稍後再試", "signature": "簽章或內容驗證沒有通過",
        "disclosure-changed": "實際的權限比卡片上多，已重新送出確認卡",
        "disclosure-unconfirmed": "這個版本的權限沒辦法確認，已重新送出確認卡",
        "unknown": "發生問題，沒有完成",
    },
    "en": {
        "cancelled": "you cancelled it in Navide",
        "interrupted": "Navide closed before it finished",
        "consent-required": "going back to that version needs your consent again in Navide",
        "version-gone": "the kept version is no longer the one you approved",
        "incomplete": "the request is missing details it needs",
        "download-failed": "the download failed, try again later",
        "signature": "its signature or contents didn’t verify",
        "disclosure-changed": "it asks for more than the card listed; a new card was sent",
        "disclosure-unconfirmed": "its permissions couldn’t be confirmed; a new card was sent",
        "unknown": "something went wrong, so it wasn’t finished",
    },
}

#: What the agent is asked to pass on while a request waits for the user: the
#: main bot is named, so /pending is not sent to a bot others write to.
ON_THE_COMPUTER = "Tell the user to answer it on the computer."
IN_THE_MAIN_BOT = ("Tell the user they can answer it on the computer, or by sending /pending in their direct chat "
                   "with {bot}, until it expires.")

_VERBS = {
    "zh-TW": {
        "scheduler.remove": "已刪除排程", "scheduler.update": "已修改排程",
        "scheduler.enable": "已啟用排程", "scheduler.disable": "已停用排程",
        "scheduler.run_now": "已立即執行排程", "plan.approve": "已核准計畫",
        "share.extend": "已延長分享連結", "share.purge": "已撤銷分享連結",
        "share.create": "已建立分享連結", "share.revoke": "已撤銷分享連結",
        "account.rename": "已重新命名帳號", "account.reorder": "已調整帳號順序",
        "workspace.rename": "已修改工作區名稱", "pane.reorder": "已移動分格",
        "plugin.setting": "已修改外掛設定", "plan.pin": "已變更計畫釘選",
        "plan.delete": "已將計畫移至垃圾桶", "plan.archive": "已變更計畫封存",
        "plan.rename": "已重新命名計畫", "plan_note.edit": "已修改審查留言",
        "plan_note.delete": "已刪除審查留言", "plan_todo.edit": "已修改待辦",
        "plan_todo.delete": "已刪除待辦",
        "account.add": "已新增 CLI 帳號",
        "account.delete": "已刪除 CLI 帳號",
        "mcp_server.add": "已新增 MCP 伺服器",
        "mcp_server.update": "已修改 MCP 伺服器",
        "mcp_server.command": "已設定 MCP 伺服器的指令",
        "mcp_server.enable": "已啟用 MCP 伺服器",
        "mcp_server.disable": "已停用 MCP 伺服器",
        "memory.update": "已修改指示檔",
        "memory.restore": "已還原指示檔",
        "skill.create": "已新增技能",
        "skill.update": "已修改技能",
        "skill.delete": "已將技能移至垃圾桶",
        "skill.migrate": "已移入共用庫",
        "skill.restore": "已將技能移回原本的 CLI 資料夾",
        "group_chat.create": "已建立群組頻道",
        "commander.create": "已建立指揮官",
        "ship_log.detection_confirm": "AI 已依你的回覆記進上線紀錄",
        "ship_log.detection_dismiss": "已忽略偵測到的部署指令",
        "group_chat.update": "已修改群組頻道",
        "group_chat.members": "已調整群組頻道成員",
        "group_chat.delete": "已刪除群組頻道",
        "execution.enable": "已啟用系統排程",
        "execution.disable": "已停用系統排程",
        "execution.remove": "已刪除系統排程",
        "webhook.create": "已建立 Webhook 觸發",
        "webhook.enable": "已開啟 Webhook 觸發",
        "webhook.disable": "已關閉 Webhook 觸發",
        "webhook.attended": "已關閉 Webhook 觸發的無人值守",
        "webhook.rotate": "已更換 Webhook 觸發的金鑰",
        "channel.remove": "已解除聊天室綁定",
        "failover.policy": "已修改額度耗盡時的帳號切換",
        "share.rekey": "已換新分享連結",
        "share.export": "已匯出設定包",
        "share.import": "已匯入設定包",
        "share.import_command": "已匯入設定包",
        "webhook.create_unguarded": "已建立 Webhook 觸發",
        "webhook.unattended_on": "已開啟 Webhook 觸發的無人值守",
        "plugin.resume_all": "已全部恢復第三方 Navide 外掛",
        "plugin.network_on": "已開啟「只允許已宣告的網路主機」",
        "plugin.network_off": "已關閉「只允許已宣告的網路主機」",
        "plugin.prerelease": "已修改「接收預覽版」",
        "plugin.notify_agents_on": "已開啟「通知 agent 分格」",
        "plugin.notify_agents_off": "已關閉「通知 agent 分格」",
        "plugin.restart": "已重新啟動 Navide 外掛",
        "plugin_pack.remove": "已解除安裝 Navide 外掛組合",
        "plugin_dev.reload": "已重新載入開發中的 Navide 外掛",
        "plugin_dev.remove": "已移除開發中的 Navide 外掛資料夾",
        "testplace.join": "已加入測試",
        "testplace.leave": "已退出測試",
        "testplace.code_revoke": "已撤銷公開測試代碼",
        "testplace.promote": "已把測試版送進 Navide 市集審核",
        "app_update.download": "已開始下載 Navide 新版本",
        "app_update.install": "即將重新啟動 Navide 以安裝新版本",
        "app_update.settings": "已修改 Navide 的更新設定",
        "app_update.channel_beta": "已把 Navide 更新頻道改成測試版",
        "tab.reorder": "已重新排列分頁",
        "window.detach_group": "已把分頁移到自己的視窗",
        "pane.minimize": "已把分格縮到側邊欄",
        "pane.restore": "已還原分格",
        "pane.collapse": "已收合分格",
        "pane.expand": "已展開分格",
        "pane.mute": "已把分格的通知靜音",
        "pane.unmute": "已取消分格的通知靜音",
        "workspace.pin": "已在最近的工作區固定",
        "workspace.unpin": "已在最近的工作區取消固定",
        "workspace.remove": "已從最近的工作區移除",
        **{k: v["zh-TW"] for k, v in _AREA_VERBS.items()},
    },
    "en": {
        "scheduler.remove": "Deleted schedules", "scheduler.update": "Changed schedules",
        "scheduler.enable": "Enabled schedules", "scheduler.disable": "Disabled schedules",
        "scheduler.run_now": "Ran schedules now", "plan.approve": "Approved plan",
        "share.extend": "Extended share links", "share.purge": "Revoked share links",
        "share.create": "Created share links", "share.revoke": "Revoked share links",
        "account.rename": "Renamed accounts", "account.reorder": "Reordered accounts",
        "workspace.rename": "Renamed workspace", "pane.reorder": "Moved pane",
        "plugin.setting": "Changed plugin settings", "plan.pin": "Changed plan pins",
        "plan.delete": "Moved plans to the Trash", "plan.archive": "Changed plan archiving",
        "plan.rename": "Renamed plans", "plan_note.edit": "Edited review notes",
        "plan_note.delete": "Deleted review notes", "plan_todo.edit": "Edited todos",
        "plan_todo.delete": "Deleted todos",
        "account.add": "Added CLI accounts",
        "account.delete": "Deleted CLI accounts",
        "mcp_server.add": "Added MCP servers",
        "mcp_server.update": "Changed MCP servers",
        "mcp_server.command": "Set the command of MCP servers",
        "mcp_server.enable": "Turned on MCP servers",
        "mcp_server.disable": "Turned off MCP servers",
        "memory.update": "Edited instruction files",
        "memory.restore": "Restored instruction files",
        "skill.create": "Created skills",
        "skill.update": "Edited skills",
        "skill.delete": "Moved skills to the Trash",
        "skill.migrate": "Moved skills into the shared library",
        "skill.restore": "Moved skills back to their CLI folder",
        "group_chat.create": "Created group chats",
        "commander.create": "Created commanders",
        "ship_log.detection_confirm": "AI added it to the shipped log from your reply",
        "ship_log.detection_dismiss": "Ignored detected deploy commands",
        "group_chat.update": "Changed group chats",
        "group_chat.members": "Changed group chat members",
        "group_chat.delete": "Deleted group chats",
        "execution.enable": "Enabled system jobs",
        "execution.disable": "Disabled system jobs",
        "execution.remove": "Removed system jobs",
        "webhook.create": "Created webhook triggers",
        "webhook.enable": "Turned on webhook triggers",
        "webhook.disable": "Turned off webhook triggers",
        "webhook.attended": "Turned off running unattended for webhook triggers",
        "webhook.rotate": "Replaced the keys of webhook triggers",
        "channel.remove": "Unbound panes from their chats",
        "failover.policy": "Changed the account switch when quota runs out",
        "share.rekey": "Replaced share links",
        "share.export": "Exported a settings bundle",
        "share.import": "Imported a settings bundle",
        "share.import_command": "Imported a settings bundle",
        "webhook.create_unguarded": "Created webhook triggers",
        "webhook.unattended_on": "Turned on running unattended for webhook triggers",
        "plugin.resume_all": "Resumed all third-party Navide plugins",
        "plugin.network_on": "Turned on Only allow declared network hosts",
        "plugin.network_off": "Turned off Only allow declared network hosts",
        "plugin.prerelease": "Changed Get pre-releases",
        "plugin.notify_agents_on": "Turned on Notify agent panes",
        "plugin.notify_agents_off": "Turned off Notify agent panes",
        "plugin.restart": "Restarted Navide plugins",
        "plugin_pack.remove": "Uninstalled Navide plugin packs",
        "plugin_dev.reload": "Reloaded developer Navide plugins",
        "plugin_dev.remove": "Removed developer Navide plugin folders",
        "testplace.join": "Joined tests",
        "testplace.leave": "Left tests",
        "testplace.code_revoke": "Revoked public test codes",
        "testplace.promote": "Sent test builds to Navide Marketplace review",
        "app_update.download": "Started downloading the new Navide version",
        "app_update.install": "Navide restarts shortly to install the new version",
        "app_update.settings": "Changed the Navide update settings",
        "app_update.channel_beta": "Switched the Navide update channel to Beta",
        "tab.reorder": "Reordered tabs",
        "window.detach_group": "Opened tabs in their own window",
        "pane.minimize": "Minimized panes to the sidebar",
        "pane.restore": "Restored panes",
        "pane.collapse": "Collapsed panes",
        "pane.expand": "Expanded panes",
        "pane.mute": "Muted pane notifications",
        "pane.unmute": "Unmuted pane notifications",
        "workspace.pin": "Pinned recent workspaces",
        "workspace.unpin": "Unpinned recent workspaces",
        "workspace.remove": "Removed workspaces from the recent list",
        **{k: v["en"] for k, v in _AREA_VERBS.items()},
    },
}
_STRINGS = {
    "zh-TW": {
        "fallback": "已完成修改", "count": "（{n} 項）", "more": "另外 {n} 項", "by": " · {pane}",
        "restore": "刪除的排程 24 小時內可以在排程面板的「已刪除」分頁復原。",
        "unasked": "這不是你下的指令，是 {pane} 自己提出的。",
        "unasked_outside": "這不是你下的指令，是外部工具自己提出的。",
        "instructed_before": "你先前交代過這個分格，但它後來又收到別的內容，無法確認這項是不是你要的。",
        "button_only": "這項只能由你親手確認。",
        "irreversible": "刪了就不能復原。",
        "card_title": "{pane} 想做一項修改，要執行嗎？", "approve": "執行", "reject": "不要",
        "decided_ok": "已執行。", "decided_no": "已取消。", "spent": "這個按鈕已經用過或已過期。",
        "expired": "這張確認卡太久沒有回答，已經失效。還需要的話，請再說一次。",
        "press_in_dm": "這張卡片要在和機器人的私訊裡按。",
        "press_not_listed": "只有允許名單上的人可以按這張卡片。",
        "wrong_chat": "這張卡片不在這個聊天。",
        "part": "（{i}/{n}）", "continued": "（接上則）",
        "resend_hint": "卡片沒送完整，回覆「重送」就會重新送一次。",
        "not_applied": "沒有套用。", "not_applied_why": "沒有套用：{reason}。",
        "elsewhere_completed": "這項變更已經在電腦上核准並套用。",
        "elsewhere_failed": "這項變更已經在電腦上核准，但沒能套用。",
        "elsewhere_rejected": "這項變更已經在電腦上拒絕。",
        "still_working": "電腦還在處理，有結果會再通知你。",
        "no_record": "已套用，但沒有留下變更紀錄。",
        "read_outside": "這個分格剛讀過外部內容。",
        "plugin_high_risk": "外掛標為高風險。",
        "cannot_undo": "不能復原",
        "not_all_kept": "原來的內容沒有完整留下，不能復原。",
        "last_kept": "修改前的內容可以在「設定 → 記憶」還原，但只保留最近一版。",
        "resend_word": "重送",
        "security_warning": "🔴 安全警告：{text}", "warn_line": "⚠️ {text}",
        "window_notice_title": "請到電腦上確認", "window_notice_body": "這類請求只能在電腦上確認。",
        "window_notice_wants": "{pane} 想在電腦上做一項修改。",
        "requested_by": "{pane} 提出",
    },
    "en": {
        "fallback": "Done", "count": " ({n})", "more": "and {n} more", "by": " · {pane}",
        "restore": "Deleted schedules can be restored from the Deleted tab of the Schedule panel for 24 hours.",
        "unasked": "You didn't ask for this \u2014 {pane} did.",
        "unasked_outside": "You didn't ask for this \u2014 an outside tool did.",
        "instructed_before": "You gave this pane an instruction earlier, but it has received something else since, "
                             "so it isn't clear whether you asked for this.",
        "button_only": "Only you can confirm this, by tapping.",
        "irreversible": "Once deleted, this can't be undone.",
        "card_title": "{pane} wants to make this change. Go ahead?", "approve": "Go ahead",
        "reject": "Don't", "decided_ok": "Done.", "decided_no": "Cancelled.",
        "spent": "This button was already used or has expired.",
        "expired": "This confirmation card went unanswered for too long and no longer works. If you still want it, ask again.",
        "press_in_dm": "Press this card in your direct messages with the bot.",
        "press_not_listed": "Only people on the allowed list can press this card.",
        "wrong_chat": "This card isn't in this chat.",
        "part": "({i}/{n}) ", "continued": "(continued)",
        "resend_hint": "The card was not sent in full. Reply \"resend\" to have it sent again.",
        "not_applied": "Not applied.", "not_applied_why": "Not applied: {reason}.",
        "elsewhere_completed": "This change was approved and applied on the computer.",
        "elsewhere_failed": "This change was approved on the computer but could not be applied.",
        "elsewhere_rejected": "This change was turned down on the computer.",
        "still_working": "The computer is still working on this; you'll get the result when it's done.",
        "no_record": "Applied, but no change record was kept.",
        "read_outside": "This pane had read content from outside.",
        "plugin_high_risk": "The plugin marked this as high risk.",
        "cannot_undo": "Can't be undone",
        "not_all_kept": "The previous content wasn't fully kept, so this can't be undone.",
        "last_kept": "The previous content can be restored in Settings → Memory, but only the most recent previous version is kept.",
        "resend_word": "resend",
        "security_warning": "🔴 Security warning: {text}", "warn_line": "⚠️ {text}",
        "window_notice_title": "Confirm on your computer",
        "window_notice_body": "This kind of request can only be confirmed on your computer.",
        "window_notice_wants": "{pane} wants to make a change on the computer.",
        "requested_by": "Requested by {pane}",
    },
}
#: Kinds whose chat card only tells the user: no buttons, no question; they
#: are answered on the computer's card alone.
NOTICE_ONLY_KINDS = frozenset({"plugin.web_credential_use_high"})
#: A high-risk saved sign-in, as the chat is told of it: a heading, a line
#: per site, and where it is confirmed.
_HIGH_RISK_NOTICE = {
    "zh-TW": {"title": "代填帳密通知 — 高風險",
              "line": "分格「{pane}」要代填 {label} 的 {username}（高風險）。",
              "confirm": "請在電腦上用 Touch ID 或系統密碼確認。"},
    "en": {"title": "Sign-in fill notice \u2014 High risk",
           "line": "Pane \u201c{pane}\u201d wants to fill {username} on {label} (high risk).",
           "confirm": "Confirm on your computer with Touch ID or your system password."},
}
#: Punctuation and phrasing the code puts around values, per language.
#: ``cjk_spacing``: a space goes where a Latin word or digit meets CJK text.
#: ``of``: how a title phrase's ``{of}`` (whose items, a CLI name) is put in,
#: with whatever word goes with it ("{of}" here; " von {of}" in German);
#: with no name the whole of it is left out. zh-TW and en word it in code.
_GRAMMAR = {
    "zh-TW": {
        "colon": "：", "list_sep": "、", "value_hidden": "（值不顯示）", "unknown_workspace": "不明的工作區",
        "workspace_pair": "{pane}（{workspace}）", "pair": "{key}：{value}",
        "could_not": "沒能完成變更", "reason": "原因：{reason}",
        "hidden_args_one": "第 {v} 個參數的值不顯示", "hidden_args_many": "第 {first}、{last} 個參數的值不顯示",
        "cjk_spacing": True, "of": "{of}",
    },
    "en": {
        "colon": ": ", "list_sep": ", ", "value_hidden": "(value hidden)", "unknown_workspace": "an unknown workspace",
        "workspace_pair": "{pane} ({workspace})", "pair": "{key}: {value}",
        "could_not": "Could not make the change", "reason": "Reason: {reason}",
        "hidden_args_one": "The value of argument {v} is hidden",
        "hidden_args_many": "The values of arguments {first} and {last} are hidden",
        "cjk_spacing": False, "of": "{of}",
    },
}
#: How a card's title is put together in the languages that word it from
#: locale data (every language but zh-TW and en): ``title`` holds
#: ``{subject}`` (who asks) and ``{phrases}`` (what, joined with ``sep``
#: and, before the last, ``last``).
_ASK_WRAP = {"en": {"title": "{subject} wants to {phrases}. Go ahead?", "says": "{subject} wants to {phrases}.",
                    "sep": ", ", "last": " and "}}

#: The card languages: zh-TW and en are worded here, the rest in
#: change_gate_locales/<code>.json (en is the renderer's en-US).
LOCALES = ("zh-TW", "zh-CN", "en", "ja-JP", "ko-KR", "de-DE", "fr-FR", "es-ES", "pt-BR", "ru-RU", "vi-VN")
_BY_PREFIX = {"en": "en", "ja": "ja-JP", "ko": "ko-KR", "de": "de-DE", "fr": "fr-FR", "es": "es-ES",
              "pt": "pt-BR", "ru": "ru-RU", "vi": "vi-VN"}


def _lang(lang: str) -> str:
    """The card language for a locale: Traditional Chinese for zh-TW, zh-HK,
    zh-MO and zh-Hant, Simplified for any other zh, else by its language
    (English when unknown or empty)."""
    raw = str(lang or "").strip().replace("_", "-").lower()
    if raw.startswith("zh"):
        traditional = raw.split("-")[1:2] in (["tw"], ["hk"], ["mo"], ["hant"])
        return "zh-TW" if traditional else "zh-CN"
    return _BY_PREFIX.get(raw.split("-")[0], "en")


_SPEAKER_REFUSAL = {
    "zh-TW": "不能移除你正在用來下指令的這個帳號。",
    "en": "You can't remove the account you're giving commands from.",
}


def speaker_refusal_text(lang: str = "") -> str:
    """Why a chat account may not take itself off the allowed list."""
    return _SPEAKER_REFUSAL[_lang(lang)]


def s(key: str, lang: str = "", **kw: Any) -> str:
    return _STRINGS[_lang(lang)][key].format(**kw)


# What a carried-out change means, said once under the summary the user reads.
_SETTING_DONE: dict[tuple[str, Any], dict[str, str]] = {
    ("guard.enabled", False): {"zh-TW": "Guard 已關閉：agent 執行的指令不再檢查，外掛的網路限制停用，"
                                        "無人值守的 Webhook 也不再經過檢查。",
                               "en": "Guard is off; commands agents run are no longer checked, plugins' network "
                                     "limits no longer apply, and unattended webhook runs go unchecked."},
    ("guard.commands_enabled", False): {"zh-TW": "已關閉危險指令檢查，之後 agent 執行的指令不會再經過 Guard 檢查。",
                                        "en": "The dangerous-command check is off; commands agents run are no "
                                              "longer checked by Guard."},
    # The switches under Guard say what the row on its page says.
    ("guard.recheck_enabled", False): {
        "zh-TW": "已關閉：動手前又收到別的訊息時，不會再問你。",
        "en": "Off: you are not asked again when another message arrives before the change."},
    ("guard.recheck_enabled", True): {
        "zh-TW": "你交代的修改，動手前又收到別的訊息時。",
        "en": "When another message arrives before a change you asked for is made."},
    ("guard.mask_enabled", False): {
        "zh-TW": "已關閉：傳到聊天軟體的文字，以及手機上的提問、回覆和確認卡，不會遮住金鑰和密碼。",
        "en": "Off: keys and passwords are not masked in text sent to chat apps, or in questions, "
              "replies and confirmation cards on your phone."},
    ("guard.mask_enabled", True): {
        "zh-TW": "傳到聊天軟體的文字，以及手機上的提問、回覆和確認卡，遮住認得出來的；聊天傳送失敗的紀錄也是。",
        "en": "Masks the ones it recognizes in text sent to chat apps, and in questions, replies "
              "and confirmation cards on your phone; also in the record of failed chat sends."},
    ("guard.review_enabled", False): {
        "zh-TW": "已關閉：AI 審查會套用專案帶來的設定。",
        "en": "Off: AI reviews use the settings the project brings."},
    ("guard.review_enabled", True): {
        "zh-TW": "不套用專案帶來的設定，禁止規則除外。",
        "en": "The settings a project brings are not used, except its deny rules."},
    ("guard.git_enabled", False): {
        "zh-TW": "已關閉：查看 Git 時，可能會執行專案指定的程式。",
        "en": "Off: viewing Git may run programs the project specifies."},
    ("guard.git_enabled", True): {
        "zh-TW": "有些檔案會改成顯示原始內容。",
        "en": "Some files are shown with their raw contents instead."},
    ("agentTeam.yolo", True): {"zh-TW": "已開啟 YOLO，所有 CLI 之後都不會再詢問權限。",
                               "en": "YOLO is on; no CLI will ask for permission from now on."},
}
#: One CLI's permission bypass turned on, said with that CLI's name.
_CLI_FORCE_ON = {"zh-TW": "已讓 {cli} 一律略過權限詢問，之後不會再詢問。",
                 "en": "{cli} now skips permission prompts."}
_CLI_PERMISSION = "agentTeam.cliPermission."


def discloses(key: str, value: Any) -> bool:
    """Whether the summary after setting ``key`` to ``value`` says what it
    means, so it is shown as a disclosure. One CLI's permission bypass turned
    on is disclosed as YOLO is."""
    if key.startswith(_CLI_PERMISSION) and value == "force-on":
        return True
    return _setting_done(key, value) is not None


def _setting_done(key: str, value: Any) -> dict[str, str] | None:
    """The carried-out note for ``key`` set to ``value``; notes are keyed by
    plain values, so a list or a mapping has none (and cannot be looked up)."""
    if not isinstance(value, (bool, int, float, str, type(None))):
        return None
    return _SETTING_DONE.get((key, value))


def _setting_done_lines(items: list[Any], code: str) -> list[str]:
    lines: list[str] = []
    for item in items:
        detail = item.get("detail") if isinstance(item, dict) else None
        if not isinstance(detail, dict) or not detail.get("setting"):
            continue
        key = str(detail["setting"])
        done = _setting_done(key, detail.get("to"))
        line = done[code] if done else ""
        if key.startswith(_CLI_PERMISSION) and detail.get("to") == "force-on":
            line = _CLI_FORCE_ON[code].format(cli=clean(key.removeprefix(_CLI_PERMISSION)))
        if line and line not in lines:
            lines.append(line)
    return lines


def summary_text(payload: dict[str, Any], lang: str = "") -> str:
    from . import guard_off

    code = _lang(lang)
    kind = str(payload.get("kind") or "")
    items = _labelled(payload.get("items") or [], kind, code)
    pane = clean(payload.get("pane_name") or "")
    if payload.get("outside") is True:
        pane = _outsider(payload.get("client_name"), code)
    lines: list[str] = []
    groups = _groups(items[:LIST_MAX], lambda item: _verb(kind, item, code))
    for n, (head, group) in enumerate(groups):
        count = s("count", code, n=len(group)) if len(group) > 1 else ""
        lines.append(head + count + (s("by", code, pane=pane) if pane and n == 0 else ""))
        if kind in _NO_ITEM_NAME:
            continue
        for item in group:
            lines.append(f"\u2022 {_name(item, code)}")
            lines.extend(_gave_lines(item, code))
            lines.extend(_masked_lines(item, code))
            lines.extend(_starts_lines(item, code))
            if isinstance(item.get("granted"), dict):
                # Approved in the user's own words, never on a card: what it was given.
                lines.extend(CONTINUED_INDENT + line for line in capability_lines(item["granted"], code))
            lines.extend(_elsewhere_lines(item, code))
            lines.extend(_moved_lines(item, code))
    if not lines:
        lines.append((_VERBS[code].get(kind) or _STRINGS[code]["fallback"])
                     + (s("by", code, pane=pane) if pane else ""))
    if len(items) > LIST_MAX:
        lines.append("\u2022 " + s("more", code, n=len(items) - LIST_MAX))
    if payload.get("cannot_undo") is True:
        lost = kind not in ("memory.update", *guard_off.KEPT_OR_ASKED) and any(guard_off.gone(kind, i) for i in items)
        lines.append(s("not_all_kept" if lost else "cannot_undo", code))
    if payload.get("last_kept") is True:
        lines.append(s("last_kept", code))
    if kind == "scheduler.remove":
        lines.append(s("restore", code))
    if kind in _NOTES and kind not in _CARD_ONLY_NOTES:
        lines.append(_note(kind, items, code))
    if kind == "setting.set":
        lines.extend(_setting_done_lines(items, code))
    if any(item.get("no_record") is True for item in items):
        lines.append(s("no_record", code))  # nothing in the record to undo it from
    if any(item.get("high_risk") is True for item in items):
        lines.append(s("plugin_high_risk", code))
    if payload.get("read_outside") is True:
        lines.append(s("read_outside", code))
    return "\n".join(lines)


def _outsider(name: Any, code: str) -> str:
    """A program outside Navide, marked as one: the name is its own word."""
    name = clean(name or "")
    return _NAMES[code]["outside"] + (f": {name}" if name else "")


def who(actor: dict[str, Any], lang: str = "") -> str:
    """Who made a recorded change ("" when it does not say)."""
    if actor.get("kind") == "external":
        return _outsider(actor.get("client_name"), _lang(lang))
    return clean(actor.get("pane_name") or actor.get("address") or "")


def change_words(row: dict[str, Any], lang: str = "") -> dict[str, str]:
    """A recorded change in words: ``what`` was done, to what (``name``), and
    what it was and is now ("" when there is no short way to say it)."""
    code, kind = _lang(lang), str(row.get("kind") or "")
    item = {"id": row.get("target_id"), "label": row.get("label"), "detail": {}}
    before = row["before"] if isinstance(row.get("before"), dict) else {}
    after = row["after"] if isinstance(row.get("after"), dict) else {}
    was = now = ""
    if kind in ("scheduler.update", "scheduler.remove") and isinstance(before.get("schedule"), dict):
        same = before["schedule"].get("kind") and _when(before["schedule"], code)
        then = _when(after["schedule"], code) if isinstance(after.get("schedule"), dict) else ""
        if kind == "scheduler.remove" or then != same:
            was, now = same or "", then
    if not was and not now and isinstance(before.get("name"), str) and isinstance(after.get("name"), str):
        was, now = (clean(before["name"]), clean(after["name"])) if before["name"] != after["name"] else ("", "")
    return {"what": _verb(kind, item, code), "name": "" if kind in _NO_ITEM_NAME else _name(item, code),
            "was": was, "now": now}


def _gave_lines(item: dict[str, Any], code: str) -> list[str]:
    """What a reload the user's instruction carried out gave a developer
    folder, under its name in the summary: told to the user, not only to the agent."""
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    if not detail.get("new_permissions"):
        return [CONTINUED_INDENT + _UNTRUSTED_FOLDER[code]] if detail.get("untrusted") else []
    shown = capability_lines({"capabilities": detail.get("capabilities") or []}, code)
    lines = [_GAVE_PERMISSIONS[code], *shown] + ([_UNTRUSTED_FOLDER[code]] if detail.get("untrusted") else [])
    return [CONTINUED_INDENT + line for line in lines]


def _masked_lines(item: dict[str, Any], code: str) -> list[str]:
    """How many keys an exported settings bundle had masked, told to the user
    under its name in the summary, as the card tells it."""
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    n = detail.get("masked_keys")
    return [CONTINUED_INDENT + _FIELDS[code]["masked_keys"].format(v=n)] if isinstance(n, int) and n > 0 else []


def _starts_lines(item: dict[str, Any], code: str) -> list[str]:
    """The pipeline a webhook starts, under the webhook's name in the summary
    as on its card."""
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    name = clean(detail.get("pipeline") or "")
    return [CONTINUED_INDENT + _FIELDS[code]["pipeline"].format(v=name)] if name else []


def failure_reason(error: str) -> str:
    """The reason key for what a main window finished a plugin request with:
    the same reading as autoFailureReason in pluginAgentRequestApply.ts. Any
    other text (a Host or network message) is never shown as is."""
    known = {"not-applied": "cancelled", "interrupted": "interrupted",
             "the request names no staged package": "incomplete",
             "the request names no version": "incomplete",
             "the file is not the one the request showed": "signature",
             "disclosure-changed": "disclosure-changed", "disclosure-unconfirmed": "disclosure-unconfirmed"}
    error = str(error or "")
    if error in known:
        return known[error]
    if error.startswith("consent-required:"):
        return "consent-required"
    if error.startswith("the version kept for rollback is "):
        return "version-gone"
    if re.search(r"download failed|fetch failed|ENOTFOUND|ECONNRESET|ECONNREFUSED|ETIMEDOUT", error, re.I):
        return "download-failed"
    if re.search(r"PluginVerifyError|RegistryTrustError", error):
        return "signature"
    return "unknown"


def change_failure_text(kind: str, item: dict[str, Any], error: str, lang: str = "") -> str:
    """What the chat is told when a change it approved could not be carried out."""
    code = _lang(lang)
    head = (_AREA_FAILED.get(kind) or {}).get(code) or _GRAMMAR[code]["could_not"]
    why = _GRAMMAR[code]["reason"].format(reason=_FAILURE_REASONS[code][failure_reason(error)])
    return f"{head}\n\u2022 {_name(item, code)}\n{why}"


#: Before what the chat is told again when the first word on a change was wrong.
_CORRECTION = {"zh-TW": "更正：", "en": "Correction: "}


def correction_text(kind: str, item: dict[str, Any], status: str, error: str = "", lang: str = "") -> str:
    """What the chat is told when a change it heard the outcome of turned out
    otherwise (``status``: completed or failed)."""
    code = _lang(lang)
    body = (summary_text({"kind": kind, "items": [item], "cannot_undo": item.get("cannot_undo")}, code) if status == "completed"
            else change_failure_text(kind, item, error, code))
    return _CORRECTION[code] + body


def _elsewhere_lines(item: dict[str, Any], code: str) -> list[str]:
    """The panes from another workspace a group chat change took in, under
    its name in the summary: as the card would have named them."""
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    if not detail.get("elsewhere"):
        return []
    return [CONTINUED_INDENT + line for line in _field_lines({"elsewhere": detail["elsewhere"]}, code)]
#: What making an existing pane a commander moves: (on the card, in the summary after).
_MOVES = {
    "zh-TW": ("會把這個分格的 {b} 個頻道綁定和 {s} 個排程移到指揮官名下。",
              "已把這個分格的 {b} 個頻道綁定和 {s} 個排程移到指揮官名下。"),
    "en": ("Moves this pane's {b} chat bindings and {s} schedules to the commander.",
           "Moved this pane's {b} chat bindings and {s} schedules to the commander."),
}


def _moves_line(moves: Any, code: str, done: bool) -> list[str]:
    if not isinstance(moves, dict):
        return []
    return [_MOVES[code][done].format(b=int(moves.get("bindings") or 0), s=int(moves.get("schedules") or 0))]


def _moved_lines(item: dict[str, Any], code: str) -> list[str]:
    """What making an existing pane a commander moved, under its name in the summary."""
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    return [CONTINUED_INDENT + line for line in _moves_line(detail.get("moves"), code, True)]


def card_text(request: dict[str, Any], lang: str = "") -> str:
    return "\n".join(line for block in _card_blocks(request, _lang(lang)) for line in block)


def card_parts(request: dict[str, Any], lang: str = "", fits: Callable[[str], bool] | None = None,
               shown: Callable[[str], str] | None = None) -> list[str]:
    """The card as the messages it is sent in: one while ``fits`` (whether a
    message goes out as it is) allows, else whole items to a message, numbered,
    and an item cut between its lines only when it alone does not fit.
    ``shown`` makes each line what the chat may see (secrets masked) before
    anything is cut: a cut never splits a secret the mask would have caught.
    However long the card, every part of it is sent."""
    code = _lang(lang)
    blocks = _card_blocks(request, code)
    if shown is not None:
        blocks = [[shown(line) for line in block] for block in blocks]
    whole = "\n".join(line for block in blocks for line in block)
    if fits is None or fits(whole):
        return [whole]
    n = 1
    while True:
        parts = _pack(blocks, code, fits, s("part", code, i=n, n=n))
        if len(str(len(parts))) == len(str(n)):
            break
        n = len(parts)
    return [s("part", code, i=i, n=len(parts)) + "\n".join(lines) for i, lines in enumerate(parts, 1)]


def _pack(blocks: list[list[str]], code: str, fits: Callable[[str], bool], mark: str) -> list[list[str]]:
    """``blocks`` packed into messages that fit with a number as wide as
    ``mark`` in front."""
    cont = s("continued", code)

    def ok(lines: list[str]) -> bool:
        return fits(mark + "\n".join(lines))

    parts: list[list[str]] = []
    cur: list[str] = []
    for block in blocks:
        if ok(cur + block):
            cur += block
            continue
        if ok(block):
            parts.append(cur)
            cur = list(block)
            continue
        # Too long for any one message: it starts here, cut between lines.
        started = False
        for line in block:
            while not ok(cur + [line]):
                if cur and cur != [cont]:
                    parts.append(cur)
                    cur = [cont] if started else []
                    continue
                # The line alone is too long: as much of it as fits. What
                # follows is indented as a detail line is, so no cut can make
                # it read as a new heading or item.
                lo, hi = 1, min(len(line) - 1, CUT_PROBE_MAX)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    lo, hi = (mid, hi) if ok(cur + [line[:mid]]) else (lo, mid - 1)
                # Past the indent, so what is left gets shorter every time.
                lo = max(lo, len(CONTINUED_INDENT) + 1)
                parts.append(cur + [line[:lo]])
                cur, line = [cont], CONTINUED_INDENT + line[lo:]
            cur.append(line)
            started = True
    if cur:
        parts.append(cur)
    return parts


#: A line above a card's question, for a card that takes another's place.
_LEADS = {
    "plugin_version.publish_changed": {
        "zh-TW": "套件在詢問之後改過了，這是新的內容。",
        "en": "The package changed after you were asked; this is the new content.",
    },
}


#: The card before a CLI is first started in a folder (folder_start): its
#: question, what it means, its two buttons, and what a chat hears after Start.
_FOLDER_START = {"folder.start": {
    "zh-TW": ("要在這個資料夾啟動嗎？",
              "Navide 還沒有在這台電腦的這個資料夾啟動過 AI。啟動後，AI 可以讀寫這裡的檔案，也可能執行裡面的程式。",
              "只有信得過來源時才按「啟動」。", "啟動", "取消", "已同意，正在啟動。"),
    "en": ("Start in this folder?",
           "Navide has not started an AI in this folder on this computer before. Once started, it can read and "
           "change the files here, and may run programs in it.",
           "Press Start only if you trust where it came from.", "Start", "Cancel",
           "Allowed. Starting now."),
}}
#: What a setting the folder brings would do (folder_settings.kinds), and the
#: line for a folder with none that is known.
_FOLDER_KINDS = {
    "runs": {"zh-TW": "會執行指令", "en": "runs commands"},
    "address": {"zh-TW": "會改連線位址", "en": "changes where it connects"},
    "tools": {"zh-TW": "會接工具", "en": "connects tools"},
    "unsure": {"zh-TW": "無法確認裡面的設定會做什麼", "en": "what its settings do cannot be confirmed"},
    "none": {"zh-TW": "沒有找到認得的設定，不代表沒有。",
             "en": "No settings Navide knows were found, which does not mean there are none."},
}


#: 待確認: this wording is a draft, so the other languages say "unsure" until it
#: is settled and goes into the table above.
_FOLDER_MANY_ZH_TW = "檔案太多，沒有全部檢查"


def _folder_kind(kind: str, code: str) -> str:
    if kind == "many":
        return _FOLDER_MANY_ZH_TW if code == "zh-TW" else _FOLDER_KINDS["unsure"][code]
    return _FOLDER_KINDS[kind][code]


def _whole_path(path: Any) -> str:
    """A path as it is, however long: what would not show, or would move what
    does, is written out."""
    return "".join(
        f"‹U+{ord(ch):04X}›" if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp", "Zs") and ch != " "
        or ch in _FILLERS else ch
        for ch in str(path or "")).replace("](", "] (")


def _folder_lines(item: dict[str, Any], code: str) -> list[str]:
    settings = (item.get("detail") or {}).get("settings") or []
    return [_whole_path(item.get("label")), *(
        f"{_whole_path(one.get('name'))}{_GRAMMAR[code]['colon']}"
        + _GRAMMAR[code]["list_sep"].join(dict.fromkeys(
            _folder_kind(kind, code) for kind in one.get("kinds") or ["unsure"]))
        for one in settings)] + ([] if settings else [_FOLDER_KINDS["none"][code]])


def _card_lead(kind: str, request: dict[str, Any], code: str) -> list[str]:
    """What comes above a card's question: a warning first, above everything
    else on the card, then the line of a card that takes another's place."""
    return card_warnings(request.get("items") or [], code) + ([_LEADS[kind][code]] if kind in _LEADS else [])


def _card_blocks(request: dict[str, Any], code: str) -> list[list[str]]:
    """The card's lines: its heading, then one block per item, every item and
    every value in full."""
    if request.get("kind") in NOTICE_ONLY_KINDS:
        return _notice_blocks(request, code)
    kind, head, groups = _card_head(request, code)
    blocks = [_card_lead(kind, request, code) + head]
    for way, group in groups:
        # Two ways in one card (pin and unpin): each under its own sub-line.
        sub = [_ASKS[way][code][-1]] if len(groups) > 1 else []
        for item in group:
            said = _item_lines(kind, item, code)
            if kind in _NO_ITEM_NAME:
                # The first line already says what the item is; the new value
                # stands in the item's place.
                block = [f"\u2022 {line}" for line in said]
            else:
                block = [f"\u2022 {said[0]}"] + ["  " + line for line in said[1:]]
            blocks.append(sub + block)
            sub = []
    line = _warning_line(request, code)
    if line:
        blocks.append([line])
    blocks.extend([note] for note in _closing(request, kind, code))
    return [b for b in ([line for line in block if line] for block in blocks) if b]


def _warning_line(request: dict[str, Any], code: str) -> str:
    """A chat card's warning line for what the change does ("🔴 安全警告：…"); a
    plugin card's own warnings already head it, so none here then."""
    if card_warnings(request.get("items") or [], code):
        return ""
    warning = card_warning(request, code)
    if warning is None:
        return ""
    return s("security_warning" if warning["tone"] == "danger" else "warn_line", code, text=warning["text"])


def window_notice_text(request: dict[str, Any], lang: str = "") -> str:
    """The direct chat's notice of a card that is answered only on the computer
    (change_gate.WINDOW_ONLY_KINDS): its question, and where it is confirmed.
    No buttons go with it, and nothing it says is a link, an account or a file.
    Nothing in the chat answers it, so it says what is asked, not a question."""
    code = _lang(lang)
    kind = str(request.get("kind") or "")
    pane = clean((request.get("requester") or {}).get("pane_name") or "")
    items = _labelled(request.get("items") or [], kind, code)
    groups = _groups(items, lambda item: _way_kind(kind, item))
    (first, n), *others = [(k, len(g)) for k, g in groups] or [(kind, 0)]
    of = clean(items[0].get("label") or "") if kind in _NO_ITEM_NAME and items else ""
    wants = ask_line(first, n, pane, code, others, of=of, statement=True)
    return "\n".join([f"\U0001f4bb {s('window_notice_title', code)}", wants, s("window_notice_body", code)])


def _notice_blocks(request: dict[str, Any], code: str) -> list[list[str]]:
    """A notice-only card as the chat shows it: who fills which account on
    which site, and that it is confirmed on the computer."""
    words = _HIGH_RISK_NOTICE[code]
    pane = clean((request.get("requester") or {}).get("pane_name") or "")
    blocks = [[words["title"]]]
    for item in request.get("items") or []:
        detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
        username = next(iter(detail.get("text_lines") or []), "")
        blocks.append([_fill(words["line"], code, pane=pane, label=clean(item.get("label") or ""),
                             username=clean(username))])
    return blocks + [[words["confirm"]]]


def window_card(request: dict[str, Any], lang: str = "") -> dict[str, Any]:
    """The confirmation card as a Navide window shows it: the same words as
    card_text, split so each item can be ticked. ``title`` is the card's
    first line, ``lead`` what comes above it, ``lines`` what follows it
    before the items, ``notes`` what
    follows the items, and each item has its lines without the bullet or indent (``group`` is the sub-line
    it sits under when a card holds two ways). Every item is listed.

    Also: ``warning`` ({tone: "danger" | "warn", text} or None), ``approve_label``
    and ``reject_label`` (for all the items), ``approve_label_template`` (the
    approve label for a ticked subset, with a literal ``{n}``; None when it has
    no count), ``destructive`` (it deletes or cannot be undone) and
    ``destination`` (where a plugin's action confirmation goes, or None) and
    ``requested_by`` ("lead 提出"; "" with no pane)."""
    code = _lang(lang)
    kind, head, groups = _card_head(request, code)
    approve, reject, counted = card_labels(request, code)
    pane = clean((request.get("requester") or {}).get("pane_name") or "")
    labels = {"warning": card_warning(request, code), "approve_label": approve, "reject_label": reject,
              "approve_label_template": counted, "destructive": destructive(kind),
              "requested_by": s("requested_by", code, pane=pane) if pane else "",
              "destination": (clean(_first_detail(request, "destination"), 300) or None)
              if kind == "plugin.action_confirm" else None}
    items: list[dict[str, Any]] = []
    for way, group in groups:
        for item in group:
            entry: dict[str, Any] = {"id": str(item.get("id") or ""),
                                     "lines": _item_lines(kind, item, code) or [_name(item, code)]}
            if len(groups) > 1:
                entry["group"] = _ASKS[way][code][-1]
            items.append(entry)
    if kind == SYNC_KIND and len(head) > 1:
        # A synced record that cannot be shown in full says so above its question.
        return {"lead": head[:-1], "title": head[-1], "lines": [], "items": items, "notes": [], **labels}
    lead = _card_lead(kind, request, code)
    if labels["warning"] is not None and card_warnings(request.get("items") or [], code):
        lead = lead[1:]  # the first plugin warning is the warning box now
    return {"lead": lead,
            "title": head[0], "lines": [line for line in head[1:] if line], "items": items,
            "notes": _closing(request, kind, code), **labels}


#: The Navide Marketplace developer terms, the same page for every language.
DEVELOPER_TERMS_URL = "https://navide.dev/developer-terms/"
#: A page a card's note names, on the line after it.
_NOTE_LINKS = {"developer.apply": DEVELOPER_TERMS_URL}


#: A chat bound to a group chat rather than a pane: what binding it lets people see and do.
_GROUP_CHAT_BIND_NOTE = {
    "zh-TW": "綁定後，群組裡的人都看得到這個群組頻道的討論，白名單上的人也能插話。",
    "en": "Once bound, everyone in the chat reads this group chat's discussion, and people on the allowed list "
          "can join in.",
}


def _note(kind: str, items: list[dict[str, Any]], code: str) -> str:
    """A kind's note; a chat bound to a group chat has its own."""
    if kind.startswith("channel.bind") and any(
            isinstance(item, dict) and isinstance(item.get("detail"), dict) and item["detail"].get("group_chat")
            for item in items):
        return _GROUP_CHAT_BIND_NOTE[code]
    return _NOTES[kind][code]


def _closing(request: dict[str, Any], kind: str, code: str) -> list[str]:
    """The lines after a card's items: its kind's note and the page it names,
    that the deletion cannot be undone, and that only a press confirms it."""
    return ([_note(kind, request.get("items") or [], code)] if kind in _NOTES else []) + (
        [_NOTE_LINKS[kind]] if kind in _NOTE_LINKS else []) + (
        [s("irreversible", code)] if kind in IRREVERSIBLE_DELETES else []) + (
        [s("button_only", code)] if request.get("button_only") else [])


def _card_head(request: dict[str, Any], code: str) -> tuple[str, list[str], list[tuple[str, list[dict[str, Any]]]]]:
    """A card's kind, its lines above the items, and its items by way."""
    kind = str(request.get("kind") or "")
    if kind == SYNC_KIND:
        return kind, _sync_head(request, code), [("", request.get("items") or [])]
    if kind == "folder.start":
        return kind, list(_FOLDER_START[kind][code][:3]), [("", request.get("items") or [])]
    pane = clean((request.get("requester") or {}).get("pane_name") or "")
    items = _labelled(request.get("items") or [], kind, code)
    groups = _groups(items, lambda item: _way_kind(kind, item))
    if kind not in _ASKS and not any(k in _ASKS for k, _ in groups):
        # A kind with no wording here yet: the generic question and its summary.
        return kind, _unasked([s("card_title", code, pane=pane or _NAMES[code]["outside"]),
                               clean(request.get("summary") or "")], request, pane, code), [("", items)]
    (first, n), *others = [(k, len(g)) for k, g in groups] or [(kind, 0)]
    # An account order names its CLI on the first line (the item's label).
    of = clean(items[0].get("label") or "") if kind in _NO_ITEM_NAME and items else ""
    return kind, _unasked([ask_line(first, n, pane, code, others, of=of)], request, pane, code), groups


def _unasked(head: list[str], request: dict[str, Any], pane: str, code: str) -> list[str]:
    """Under the question: no instruction of the user's is behind it, or
    nothing tells whether the one given before other words came is."""
    if request.get("unasked") and request.get("instructed_before"):
        head.insert(1, s("instructed_before", code))
    elif request.get("unasked"):
        head.insert(1, clean(s("unasked", code, pane=pane), None) if pane else s("unasked_outside", code))
    return head


def item_lines(request: dict[str, Any], item: dict[str, Any], lang: str = "") -> list[str]:
    """One item's lines on the request's card."""
    return _item_lines(str(request.get("kind") or ""), item, _lang(lang))


def _item_lines(kind: str, item: dict[str, Any], code: str) -> list[str]:
    """One item's lines on a card: its name, then the new value it asks for
    (only the new value for a kind whose first line names the item)."""
    if kind == SYNC_KIND:
        return [_sync_label(item, code)[0], *_sync_item_lines(item, code)]
    if kind == "folder.start":
        return _folder_lines(item, code)
    details = _item_detail_lines(item.get("detail"), code, kind)
    return details if kind in _NO_ITEM_NAME else [_name(item, code), *details]


def ask_line(kind: str, count: int, pane: str = "", lang: str = "",
             also: list[tuple[str, int]] | tuple[tuple[str, int], ...] = (), of: str = "",
             statement: bool = False) -> str:
    """A confirmation card's first line: who asks to do what, to how many.

    ``kind`` is a change gate kind (pin and archive also have their way back:
    ``plan.unpin``, ``plan.unarchive``) and ``count`` how many items it
    covers: one is named without a count, more are counted ("lead wants to
    delete 8 schedules. Go ahead?"). ``also`` adds more (kind, count) parts
    to the same question, each counted ("pin 2 plans and unpin 1 plan").
    An empty ``pane`` is an outside tool. ``of`` is whose items they are,
    for a kind that says so (an account order names its CLI: "reorder the
    Claude Code accounts"). A kind without wording gets the generic
    question. ``statement``: what is asked, as a sentence, not a question
    ("lead wants to delete 8 schedules.")."""
    code = _lang(lang)
    subject = clean(pane) or _NAMES[code]["outside"]
    parts = [(kind, count), *also]
    if any(k not in _ASKS for k, _ in parts):
        return s("window_notice_wants" if statement else "card_title", code, pane=subject)
    counted = len(parts) > 1
    phrases = [_ask_phrase(k, n, code, counted, clean(of)) for k, n in parts]
    if code == "zh-TW":
        # A space only after a Latin name ("lead 想"), none after Chinese ("規劃想").
        gap = " " if subject[-1].isascii() and subject[-1].isalnum() else ""
        return f"{subject}{gap}想{'、'.join(phrases)}" + ("。" if statement else "，要執行嗎？")
    if code != "en":
        wrap = _ASK_WRAP[code]
        joined = phrases[0] if len(phrases) == 1 else wrap["sep"].join(phrases[:-1]) + wrap["last"] + phrases[-1]
        return _fill(wrap["says" if statement else "title"], code, subject=subject, phrases=joined)
    joined = phrases[0] if len(phrases) == 1 else ", ".join(phrases[:-1]) + " and " + phrases[-1]
    return f"{subject} wants to {joined}." + ("" if statement else " Go ahead?")


#: How many plural forms a counted title phrase has in a locale that tells
#: them apart; a locale not listed has one form, a plain string.
PLURAL_FORMS = {"de-DE": 2, "es-ES": 2, "fr-FR": 2, "pt-BR": 2, "ru-RU": 3}


def _plural_form(code: str, n: int) -> int:
    """Which of a locale's counted forms ``n`` takes (CLDR cardinal rules):
    one/other for de, es, fr and pt (fr and pt count 0 as one too), and
    one/few/many for ru."""
    if code == "ru-RU":
        if n % 10 == 1 and n % 100 != 11:
            return 0
        return 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2
    if code in ("fr-FR", "pt-BR"):
        return 0 if n in (0, 1) else 1
    return 0 if n == 1 else 1


def _ask_phrase(kind: str, n: int, code: str, counted: bool, of: str = "") -> str:
    if code not in ("zh-TW", "en"):
        # Locale data: (one, counted, sub); "counted" holds {n}, either may hold {of}.
        one_text, counted_text, _sub = _ASKS[kind][code]
        of = _GRAMMAR[code]["of"].format(of=of) if of else ""
        if not (n > 1 or counted):
            return _fill(one_text, code, n=n, of=of)
        if isinstance(counted_text, tuple):
            counted_text = counted_text[_plural_form(code, n)]
        return _fill(counted_text, code, n=n, of=of)
    zh_verb, measure, zh_noun, zh_tail, _zh_sub = _ASKS[kind]["zh-TW"]
    en_verb, article, one, many, en_tail, _en_sub = _ASKS[kind]["en"]
    if of and of[0].isascii() and of[0].isalnum():
        zh_of = f" {of}" + (" 的" if of[-1].isascii() and of[-1].isalnum() else "的")
    else:
        zh_of = f"{of}的" if of else ""
    zh_noun = zh_noun.format(of=zh_of)
    one = one.format(of=f"{of} " if of else "")
    countable = bool(measure) and (n > 1 or counted)
    if code == "zh-TW":
        return _zh_join(f"{zh_verb} {n} {measure}" if countable else zh_verb, zh_noun, zh_tail)
    if countable:
        return f"{en_verb} {n} {one if n == 1 else many}{en_tail}"
    return " ".join(part for part in (en_verb, article, one) if part) + en_tail


def _fill(template: str, code: str, **values: Any) -> str:
    """``template`` with its placeholders filled; in a language with
    ``cjk_spacing``, a space where a filled-in Latin word or digit meets CJK
    text ("删除 3 个排程", "lead 想")."""
    spaced = _GRAMMAR[code]["cjk_spacing"]
    out = ""
    edge = False  # whether the text before is a filled-in value
    for literal, field_name, _spec, _conv in string.Formatter().parse(template):
        if literal:
            if spaced and edge and out and _latin_edge(out[-1], literal[0]):
                out += " "
            out += literal
        edge = False
        if field_name is not None:
            value = str(values.get(field_name, ""))
            if value:
                if spaced and out and _latin_edge(out[-1], value[0]):
                    out += " "
                out += value
                edge = True
    return out


def _zh_join(*parts: str) -> str:
    """Chinese parts run together, with a space where a Latin word meets
    Chinese text ("新增 CLI 帳號", "為 Navide 外掛開啟")."""
    out = ""
    for part in parts:
        if out and part and _latin_edge(out[-1], part[0]):
            out += " "
        out += part
    return out


def _latin_edge(left: str, right: str) -> bool:
    """A Latin letter or digit on one side and a CJK character on the other."""
    def latin(ch: str) -> bool:
        return ch.isascii() and ch.isalnum()

    def cjk(ch: str) -> bool:
        return not ch.isascii() and unicodedata.category(ch).startswith("L")

    return (latin(left) and cjk(right)) or (cjk(left) and latin(right))


#: Kinds whose single item is named by the first line itself (an account order).
_NO_ITEM_NAME = frozenset({"account.reorder"})


def _groups(items: list[dict[str, Any]], key: Any) -> list[tuple[str, list[dict[str, Any]]]]:
    """Items under their key, in the order the keys first appear."""
    out: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        out.setdefault(key(item), []).append(item)
    return list(out.items())


def _direction(kind: str, item: dict[str, Any]) -> bool | None:
    """For a pin or archive change: which way this item goes."""
    field = {"plan.pin": "pinned", "plan.archive": "archived"}.get(kind)
    detail = item.get("detail")
    value = detail.get(field) if field and isinstance(detail, dict) else None
    return value if isinstance(value, bool) else None


def _way_kind(kind: str, item: dict[str, Any]) -> str:
    """The kind an item asks for, with its way back for an unpin or unarchive."""
    if _direction(kind, item) is False:
        return {"plan.pin": "plan.unpin", "plan.archive": "plan.unarchive"}[kind]
    return kind


def _verb(kind: str, item: dict[str, Any], code: str) -> str:
    way = _direction(kind, item)
    if way is not None:
        return _VERBS_WAY[code][(kind, way)]
    return _VERBS[code].get(kind) or _STRINGS[code]["fallback"]


#: What a card asks, per kind, for ask_line. zh-TW: (verb, measure word,
#: noun, tail, sub-line); en: (verb, article, singular, plural, tail,
#: sub-line). The sub-line heads this kind's items when a card holds two
#: ways (pin and unpin). An empty measure word is a change that is never
#: counted (an account order).
_ASKS: dict[str, dict[str, tuple[str, ...]]] = {
    "guard_allow.rules.add": {"zh-TW": ("新增", "條", "Guard 允許規則", "", ""),
                              "en": ("add", "a", "Guard allow rule", "Guard allow rules", "", "")},
    "guard_allow.rules.remove": {"zh-TW": ("移除", "條", "Guard 封鎖規則", "", ""),
                                 "en": ("remove", "a", "Guard deny rule", "Guard deny rules", "", "")},
    "guard_allow.terminal.set_category": {
        "zh-TW": ("關閉", "項", "終端機指令檢查", "", ""),
        "en": ("turn off", "a", "terminal command check", "terminal command checks", "", "")},
    "guard_allow.add_pattern": {"zh-TW": ("新增", "條", "終端機允許指令", "", ""),
                                "en": ("add", "a", "terminal allow pattern", "terminal allow patterns", "", "")},
    "guard_allow.remove_pattern": {"zh-TW": ("移除", "條", "終端機封鎖指令", "", ""),
                                   "en": ("remove", "a", "terminal block pattern", "terminal block patterns", "", "")},
    "guard_allow.add_exemption": {"zh-TW": ("新增", "條", "終端機例外", "", ""),
                                  "en": ("add", "a", "terminal exemption", "terminal exemptions", "", "")},
    "guard_allow.builtin.set_level": {
        "zh-TW": ("調低", "條", "Guard 內建規則的等級", "", ""),
        "en": ("lower", "a", "built-in Guard rule", "built-in Guard rules", "", "")},
    "guard_allow.branches.remove": {"zh-TW": ("移除", "個", "受保護分支", "", ""),
                                    "en": ("remove", "a", "protected branch", "protected branches", "", "")},
    "share.extend": {"zh-TW": ("延長", "個", "分享連結", "的期限", ""),
                     "en": ("extend", "a", "share link", "share links", "", "")},
    "share.purge": {"zh-TW": ("撤銷", "個", "分享連結", "", ""),
                    "en": ("revoke", "a", "share link", "share links", "", "")},
    "share.revoke": {"zh-TW": ("撤銷", "個", "分享連結", "", ""),
                     "en": ("revoke", "a", "share link", "share links", "", "")},
    "share.create": {"zh-TW": ("用分享連結公開", "份", "文件", "", ""),
                     "en": ("share", "a", "document", "documents", " by link", "")},
    "account.rename": {"zh-TW": ("重新命名", "個", "帳號", "", ""),
                       "en": ("rename", "an", "account", "accounts", "", "")},
    "pane.wake_elsewhere": {"zh-TW": ("喚醒", "", "這個分格", "", ""),
                            "en": ("wake", "this", "pane", "", "", "")},
    "pane.wake_key_unclear": {"zh-TW": ("喚醒", "", "這個分格", "", ""),
                              "en": ("wake", "this", "pane", "", "", "")},
    "pane.new_conversation": {"zh-TW": ("改用", "", "新對話接續，帳號切換到下面這個", "", ""),
                              "en": ("continue in", "a", "new conversation on the account below", "", "", "")},
    "account.switch": {"zh-TW": ("切換到", "", "下面這個帳號", "", ""),
                       "en": ("switch to", "the", "account below", "", "", "")},
    "account.reorder": {"zh-TW": ("調整", "", "{of}帳號順序", "", ""),
                        "en": ("reorder", "the", "{of}accounts", "", "", "")},
    "workspace.rename": {"zh-TW": ("修改", "個", "工作區的名稱", "", ""),
                         "en": ("rename", "the", "workspace", "workspaces", "", "")},
    "pane.reorder": {"zh-TW": ("移動", "個", "分格", "", ""), "en": ("move", "a", "pane", "panes", "", "")},
    "plugin.setting": {"zh-TW": ("修改", "個", "外掛設定", "", ""),
                       "en": ("change", "a", "plugin setting", "plugin settings", "", "")},
    "plan.pin": {"zh-TW": ("釘選", "個", "計畫", "", "釘選："), "en": ("pin", "a", "plan", "plans", "", "Pin:")},
    "plan.unpin": {"zh-TW": ("取消釘選", "個", "計畫", "", "取消釘選："),
                   "en": ("unpin", "a", "plan", "plans", "", "Unpin:")},
    "plan.archive": {"zh-TW": ("封存", "個", "計畫", "", "封存："),
                     "en": ("archive", "a", "plan", "plans", "", "Archive:")},
    "plan.unarchive": {"zh-TW": ("取消封存", "個", "計畫", "", "取消封存："),
                       "en": ("unarchive", "a", "plan", "plans", "", "Unarchive:")},
    "plan.delete": {"zh-TW": ("把", "個", "計畫", "移至垃圾桶", ""),
                    "en": ("move", "a", "plan", "plans", " to the Trash", "")},
    "plan.rename": {"zh-TW": ("重新命名", "個", "計畫", "", ""), "en": ("rename", "a", "plan", "plans", "", "")},
    "plan.approve": {"zh-TW": ("核准", "個", "計畫", "", ""), "en": ("approve", "a", "plan", "plans", "", "")},
    "plan_note.edit": {"zh-TW": ("修改", "則", "審查留言", "", ""),
                       "en": ("edit", "a", "review note", "review notes", "", "")},
    "plan_note.delete": {"zh-TW": ("刪除", "則", "審查留言", "", ""),
                         "en": ("delete", "a", "review note", "review notes", "", "")},
    "plan_todo.edit": {"zh-TW": ("修改", "個", "待辦", "", ""), "en": ("edit", "a", "todo", "todos", "", "")},
    "plan_todo.delete": {"zh-TW": ("刪除", "個", "待辦", "", ""), "en": ("delete", "a", "todo", "todos", "", "")},
    "scheduler.remove": {"zh-TW": ("刪除", "個", "排程", "", ""),
                         "en": ("delete", "a", "schedule", "schedules", "", "")},
    "scheduler.update": {"zh-TW": ("修改", "個", "排程", "", ""),
                         "en": ("change", "a", "schedule", "schedules", "", "")},
    "scheduler.enable": {"zh-TW": ("啟用", "個", "排程", "", ""),
                         "en": ("enable", "a", "schedule", "schedules", "", "")},
    "scheduler.disable": {"zh-TW": ("停用", "個", "排程", "", ""),
                          "en": ("disable", "a", "schedule", "schedules", "", "")},
    "scheduler.run_now": {"zh-TW": ("立即執行", "個", "排程", "", ""),
                          "en": ("run", "a", "schedule", "schedules", " now", "")},
    "channel_bot.remove": {"zh-TW": ("刪除", "個", "機器人", "", ""),
                           "en": ("remove", "a", "bot", "bots", "", "")},
    "channel.bind": {"zh-TW": ("綁定", "個", "聊天室", "", ""), "en": ("bind", "a", "chat", "chats", "", "")},
    "channel.bind_group": {"zh-TW": ("綁定", "個", "群組聊天室", "", ""),
                           "en": ("bind", "a", "group chat", "group chats", "", "")},
    "channel.bind_new_chat": {"zh-TW": ("綁定", "個", "聊天室", "", ""),
                              "en": ("bind", "a", "chat", "chats", "", "")},
    "skill.install": {"zh-TW": ("安裝", "個", "技能", "", ""), "en": ("install", "a", "skill", "skills", "", "")},
    "skill.delivery": {"zh-TW": ("把", "個", "技能", "提供給更多 CLI", ""),
                       "en": ("give", "a", "skill", "skills", " to more CLIs", "")},
    "plugin.install": {"zh-TW": ("安裝", "個", "外掛", "", ""), "en": ("install", "a", "plugin", "plugins", "", "")},
    "plugin.update": {"zh-TW": ("更新", "個", "外掛", "", ""), "en": ("update", "a", "plugin", "plugins", "", "")},
    "plugin.rollback": {"zh-TW": ("把", "個", "外掛", "退回舊版", ""),
                        "en": ("roll back", "a", "plugin", "plugins", "", "")},
    "plugin.remove": {"zh-TW": ("移除", "個", "外掛", "，保留資料", ""),
                      "en": ("remove", "a", "plugin", "plugins", ", keeping the data", "")},
    "plugin.purge": {"zh-TW": ("移除", "個", "外掛", "，並刪除資料", ""),
                     "en": ("remove", "a", "plugin", "plugins", " and delete the data", "")},
    "plugin.enable": {"zh-TW": ("啟用", "個", "外掛", "", ""), "en": ("turn on", "a", "plugin", "plugins", "", "")},
    "plugin.disable": {"zh-TW": ("停用", "個", "外掛", "", ""), "en": ("turn off", "a", "plugin", "plugins", "", "")},
    "plugin.install_file": {"zh-TW": ("從本機檔案安裝", "個", "外掛", "", ""),
                            "en": ("install", "a", "plugin", "plugins", " from a local file", "")},
    "setting.set": {"zh-TW": ("修改", "項", "設定", "", ""), "en": ("change", "a", "setting", "settings", "", "")},
    "plugin.git_account_add": {"zh-TW": ("新增", "個", " Git 帳號", "", ""),
                               "en": ("add", "a", "Git account", "Git accounts", "", "")},
    "plugin.git_account_bind": {"zh-TW": ("綁定", "個", " Git 帳號", "到工作區", ""),
                                "en": ("bind", "a", "Git account", "Git accounts", " to a workspace", "")},
    "plugin.git_account_use": {"zh-TW": ("使用", "個", " Git 帳號", "", ""),
                               "en": ("use", "a", "Git account", "Git accounts", "", "")},
    "plugin.issue_dispatch": {"zh-TW": ("把", "個", " issue ", "交給 agent 分格", ""),
                              "en": ("hand", "an", "issue", "issues", " to an agent pane", "")},
    "plugin.issue_spawn": {"zh-TW": ("為", "個", " issue ", "開新的 agent 分格", ""),
                           "en": ("open an agent pane for", "an", "issue", "issues", "", "")},
    "plugin.send_to_pane": {"zh-TW": ("把文字送進", "個", "分格", "", ""),
                            "en": ("send text to", "a", "pane", "panes", "", "")},
    "plugin.open_panes": {"zh-TW": ("開", "個", "分格", "", ""),
                          "en": ("open", "a", "pane", "panes", "", "")},
    "plugin.group_members": {"zh-TW": ("把", "個", "分格", "加進群組對話", ""),
                             "en": ("add", "a", "pane", "panes", " to a group chat", "")},
    "plugin.action_confirm": {"zh-TW": ("執行", "批", "動作", "", ""),
                              "en": ("run", "a", "batch of actions", "batches of actions", "", "")},
    "plugin.share_publish": {"zh-TW": ("發佈", "份", "文件", "到 Navide Cloud", ""),
                             "en": ("publish", "a", "document", "documents", " to Navide Cloud", "")},
    "plugin.share_chat": {"zh-TW": ("把", "個", "連結", "貼到聊天", ""),
                          "en": ("post", "a", "link", "links", " to a chat", "")},
    "plugin.keybindings": {"zh-TW": ("新增", "組", "快捷鍵", "", ""),
                           "en": ("add", "new", "shortcuts", "shortcuts", "", "")},
    "plugin.browser_write": {"zh-TW": ("讓 agent 使用", "個", "會操作網頁的工具", "", ""),
                             "en": ("let agents use", "a", "tool that operates web pages",
                                    "tools that operate web pages", "", "")},
    "plugin.web_credential_use": {"zh-TW": ("用存好的帳密登入", "個", "網站", "", ""),
                                  "en": ("sign in to", "a", "site", "sites", " with saved sign-in details", "")},
    "plugin.web_credential_use_high": {"zh-TW": ("用存好的帳密登入", "個", "網站", "", ""),
                                       "en": ("sign in to", "a", "site", "sites", " with saved sign-in details",
                                              "")},
    "plugin.web_credential_enter": {"zh-TW": ("請你到電腦上輸入", "個", "網站", "的帳號密碼", ""),
                                    "en": ("have you enter the sign-in details for", "a", "site", "sites",
                                           " on the computer", "")},
    "plugin.web_port": {"zh-TW": ("操作", "個", "網頁", "", ""),
                        "en": ("operate", "signed-in", "web pages", "web pages", "", "")},
    "plugin.backend_run": {"zh-TW": ("執行", "個", "外掛背景程式", "", ""),
                           "en": ("run", "its", "backend", "backends", "", "")},
    "device.approve_access": {"zh-TW": ("操作", "個", "分格", "", ""), "en": ("operate", "a", "pane", "panes", "", "")},
    "device.confirm_pairing": {"zh-TW": ("配對", "台", "裝置", "", ""), "en": ("pair with", "a", "device", "devices", "", "")},
    "device.block": {"zh-TW": ("封鎖", "台", "裝置", "", ""), "en": ("block", "a", "device", "devices", "", "")},
    "device.unblock": {"zh-TW": ("解除封鎖", "台", "裝置", "", ""), "en": ("unblock", "a", "device", "devices", "", "")},
    "device.unpair": {"zh-TW": ("取消配對", "台", "裝置", "", ""), "en": ("unpair", "a", "device", "devices", "", "")},
    "device.defer": {"zh-TW": ("暫不處理", "台", "裝置", "", ""), "en": ("set aside", "a", "device", "devices", "", "")},
    "device.rebuild_trust": {"zh-TW": ("重建", "份", "信任紀錄", "", ""),
                             "en": ("rebuild", "the", "trust record", "trust records", "", "")},
    "account.sign_in": {"zh-TW": ("登入", "個", "帳號", "", ""), "en": ("sign in", "an", "account", "accounts", "", "")},
    "plugin.workspace_write": {"zh-TW": ("修改", "個", "工作區裡的檔案", "", ""),
                               "en": ("change files in", "a", "workspace", "workspaces", "", "")},
    "plugin.agent_write": {"zh-TW": ("讓 agent 使用", "個", "會修改檔案的工具", "", ""),
                           "en": ("let agents use", "a", "tool that changes files", "tools that change files", "", "")},
    # Asked by the person who wrote to the bot (the card's requester), never by a pane.
    "pairing.approve": {"zh-TW": ("透過", "", "機器人", "下指令", ""),
                        "en": ("give commands through", "the", "bot", "bot", "", "")},
    "pairing.remove": {"zh-TW": ("從允許名單移除", "個", "成員", "", ""),
                       "en": ("remove", "a", "member", "members", " from the allowed list", "")},
    "developer.sign_in": {"zh-TW": ("開始登入", "", " Navide 市集", "", ""),
                          "en": ("start signing in to", "the", "Navide Marketplace", "", "", "")},
    "developer.apply": {"zh-TW": ("送出", "", " Navide 市集開發者申請", "", ""),
                        "en": ("submit", "a", "Navide Marketplace developer application",
                               "Navide Marketplace developer applications", "", "")},
    "developer_key.register": {"zh-TW": ("建立並登錄", "", "發布外掛用的金鑰", "", ""),
                               "en": ("create and register", "a", "key for publishing plugins", "", "", "")},
    "developer_member.add": {"zh-TW": ("新增", "位", "發行者成員", "", ""),
                             "en": ("add", "a", "publisher member", "publisher members", "", "")},
    "developer_member.remove": {"zh-TW": ("移除", "位", "發行者成員", "", ""),
                                "en": ("remove", "a", "publisher member", "publisher members", "", "")},
    "plugin_version.publish": {"zh-TW": ("發布", "個", "外掛版本", "", ""),
                               "en": ("publish", "a", "plugin version", "plugin versions", "", "")},
    "plugin_version.publish_changed": {"zh-TW": ("發布", "個", "外掛版本", "", ""),
                               "en": ("publish", "a", "plugin version", "plugin versions", "", "")},
    "plugin_version.yank": {"zh-TW": ("下架", "個", "外掛版本", "", ""),
                            "en": ("yank", "a", "plugin version", "plugin versions", "", "")},
    "account.add": {"zh-TW": ("新增", "個", "CLI 帳號", "", ""),
                   "en": ("add", "a", "CLI account", "CLI accounts", "", "")},
    "account.delete": {"zh-TW": ("刪除", "個", "CLI 帳號", "", ""),
                      "en": ("delete", "a", "CLI account", "CLI accounts", "", "")},
    "mcp_server.add": {"zh-TW": ("新增", "個", "MCP 伺服器", "", ""),
                      "en": ("add", "an", "MCP server", "MCP servers", "", "")},
    "mcp_server.update": {"zh-TW": ("修改", "個", "MCP 伺服器", "", ""),
                         "en": ("change", "an", "MCP server", "MCP servers", "", "")},
    "mcp_server.command": {"zh-TW": ("設定", "個", "MCP 伺服器", "在這台電腦執行的指令", ""),
                          "en": ("set the command", "an", "MCP server", "MCP servers", " runs on this computer", "")},
    "mcp_server.enable": {"zh-TW": ("啟用", "個", "MCP 伺服器", "", ""),
                         "en": ("turn on", "an", "MCP server", "MCP servers", "", "")},
    "mcp_server.disable": {"zh-TW": ("停用", "個", "MCP 伺服器", "", ""),
                          "en": ("turn off", "an", "MCP server", "MCP servers", "", "")},
    "memory.update": {"zh-TW": ("修改", "個", "指示檔", "", ""),
                     "en": ("edit", "an", "instruction file", "instruction files", "", "")},
    "memory.restore": {"zh-TW": ("把", "個", "指示檔", "還原成上一版", ""),
                      "en": ("restore", "an", "instruction file", "instruction files", " to the previous version", "")},
    "skill.create": {"zh-TW": ("在技能庫新增", "個", "技能", "", ""),
                    "en": ("add", "a", "skill", "skills", " to the skill library", "")},
    "skill.update": {"zh-TW": ("修改", "個", "技能", "", ""),
                    "en": ("edit", "a", "skill", "skills", "", "")},
    "skill.delete": {"zh-TW": ("把", "個", "技能", "移至垃圾桶", ""),
                    "en": ("move", "a", "skill", "skills", " to the Trash", "")},
    "skill.migrate": {"zh-TW": ("把", "個", "技能", "移入共用庫", ""),
                     "en": ("move", "a", "skill", "skills", " into the shared library", "")},
    "skill.restore": {"zh-TW": ("把", "個", "技能", "移回原本的 CLI 資料夾", ""),
                     "en": ("move", "a", "skill", "skills", " back out of the shared library", "")},
    "group_chat.create": {"zh-TW": ("新增", "個", "群組頻道", "", ""),
                         "en": ("create", "a", "group chat", "group chats", "", "")},
    "commander.create": {"zh-TW": ("建立", "位", "指揮官", "", ""),
                         "en": ("create", "a", "commander", "commanders", "", "")},
    "ship_log.detection_confirm": {"zh-TW": ("把", "筆", "偵測到的部署指令", "記進上線紀錄", ""),
                                   "en": ("add", "a", "detected deploy command", "detected deploy commands",
                                          " to the shipped log", "")},
    "ship_log.detection_dismiss": {"zh-TW": ("忽略", "筆", "偵測到的部署指令", "", ""),
                                   "en": ("ignore", "a", "detected deploy command", "detected deploy commands", "", "")},
    "group_chat.update": {"zh-TW": ("修改", "個", "群組頻道", "的設定", ""),
                         "en": ("change", "a", "group chat", "group chats", "", "")},
    "group_chat.members": {"zh-TW": ("調整", "個", "群組頻道", "的成員", ""),
                          "en": ("change the members of", "a", "group chat", "group chats", "", "")},
    "group_chat.delete": {"zh-TW": ("刪除", "個", "群組頻道", "", ""),
                         "en": ("delete", "a", "group chat", "group chats", "", "")},
    "execution.enable": {"zh-TW": ("啟用", "個", "系統排程", "", ""),
                        "en": ("enable", "a", "system job", "system jobs", "", "")},
    "execution.disable": {"zh-TW": ("停用", "個", "系統排程", "", ""),
                         "en": ("disable", "a", "system job", "system jobs", "", "")},
    "execution.remove": {"zh-TW": ("刪除", "個", "系統排程", "", ""),
                        "en": ("delete", "a", "system job", "system jobs", "", "")},
    "webhook.create": {"zh-TW": ("建立", "個", "Webhook 觸發", "", ""),
                      "en": ("create", "a", "webhook trigger", "webhook triggers", "", "")},
    "webhook.create_unguarded": {"zh-TW": ("建立", "個", "Webhook 觸發", "，並開放給其他人觸發", ""),
                                "en": ("create", "a", "webhook trigger", "webhook triggers", " that others can start", "")},
    "webhook.enable": {"zh-TW": ("開啟", "個", "Webhook 觸發", "", ""),
                      "en": ("turn on", "a", "webhook trigger", "webhook triggers", "", "")},
    "webhook.disable": {"zh-TW": ("關閉", "個", "Webhook 觸發", "", ""),
                       "en": ("turn off", "a", "webhook trigger", "webhook triggers", "", "")},
    "webhook.attended": {"zh-TW": ("關閉", "個", "Webhook 觸發", "的無人值守", ""),
                        "en": ("stop", "a", "webhook trigger", "webhook triggers", " running unattended", "")},
    "webhook.unattended_on": {"zh-TW": ("開啟", "個", "Webhook 觸發", "的無人值守", ""),
                             "en": ("let", "a", "webhook trigger", "webhook triggers", " run unattended", "")},
    "webhook.rotate": {"zh-TW": ("更換", "個", "Webhook 觸發", "的金鑰", ""),
                      "en": ("replace the key of", "a", "webhook trigger", "webhook triggers", "", "")},
    "channel.remove": {"zh-TW": ("解除", "個", "分格", "的聊天室綁定", ""),
                      "en": ("unbind the chat of", "a", "pane", "panes", "", "")},
    "failover.policy": {"zh-TW": ("修改", "", "額度耗盡時的帳號切換", "", ""),
                       "en": ("change", "the", "account switch when quota runs out", "", "", "")},
    "share.rekey": {"zh-TW": ("換新", "個", "分享連結", "（舊連結會打不開）", ""),
                   "en": ("replace", "a", "share link", "share links", " (the old link stops opening)", "")},
    "share.export": {"zh-TW": ("匯出", "", "設定包", "", ""),
                    "en": ("export", "a", "settings bundle", "", "", "")},
    "share.import": {"zh-TW": ("從設定包匯入", "個", "項目", "", ""),
                    "en": ("import", "an", "item", "items", " from a settings bundle", "")},
    "share.import_command": {"zh-TW": ("從設定包匯入", "個", "項目", "，其中有會在這台電腦執行指令的 MCP 伺服器", ""),
                            "en": ("import", "an", "item", "items", " from a settings bundle, with an MCP server that runs a command on this computer", "")},
    "plugin.resume_all": {"zh-TW": ("全部恢復", "", "第三方 Navide 外掛", "", ""),
                         "en": ("resume", "all", "third-party Navide plugins", "", "", "")},
    "plugin.network_on": {"zh-TW": ("為", "個", "Navide 外掛", "開啟「只允許已宣告的網路主機」", ""),
                         "en": ("turn on Only allow declared network hosts for", "a", "Navide plugin", "Navide plugins", "", "")},
    "plugin.network_off": {"zh-TW": ("為", "個", "Navide 外掛", "關閉「只允許已宣告的網路主機」", ""),
                          "en": ("turn off Only allow declared network hosts for", "a", "Navide plugin", "Navide plugins", "", "")},
    "plugin.prerelease": {"zh-TW": ("修改", "個", "Navide 外掛", "的「接收預覽版」", ""),
                         "en": ("change Get pre-releases for", "a", "Navide plugin", "Navide plugins", "", "")},
    "plugin.notify_agents_on": {"zh-TW": ("為", "個", "Navide 外掛", "開啟「通知 agent 分格」", ""),
                               "en": ("turn on Notify agent panes for", "a", "Navide plugin", "Navide plugins", "", "")},
    "plugin.notify_agents_off": {"zh-TW": ("為", "個", "Navide 外掛", "關閉「通知 agent 分格」", ""),
                                "en": ("turn off Notify agent panes for", "a", "Navide plugin", "Navide plugins", "", "")},
    "plugin.restart": {"zh-TW": ("重新啟動", "個", "Navide 外掛", "", ""),
                      "en": ("restart", "a", "Navide plugin", "Navide plugins", "", "")},
    "plugin_pack.remove": {"zh-TW": ("解除安裝", "個", "Navide 外掛組合", "", ""),
                          "en": ("uninstall", "a", "Navide plugin pack", "Navide plugin packs", "", "")},
    "plugin_dev.reload": {"zh-TW": ("重新載入", "個", "開發中的 Navide 外掛", "", ""),
                         "en": ("reload", "a", "developer Navide plugin", "developer Navide plugins", "", "")},
    "plugin_dev.remove": {"zh-TW": ("從 Navide 移除", "個", "開發中的 Navide 外掛資料夾", "", ""),
                         "en": ("remove", "a", "developer Navide plugin folder", "developer Navide plugin folders", " from Navide", "")},
    "testplace.join": {"zh-TW": ("用你給的代碼加入", "", "測試", "", ""),
                      "en": ("join", "a", "test", "", " with the code you gave", "")},
    "testplace.leave": {"zh-TW": ("退出", "個", "測試", "", ""),
                       "en": ("leave", "a", "test", "tests", "", "")},
    "testplace.code_revoke": {"zh-TW": ("撤銷", "個", "公開測試代碼", "", ""),
                             "en": ("revoke", "a", "public test code", "public test codes", "", "")},
    "testplace.promote": {"zh-TW": ("把", "個", "測試版", "送進 Navide 市集審核", ""),
                          "en": ("send", "a", "test build", "test builds", " to Navide Marketplace review", "")},
    "app_update.download": {"zh-TW": ("下載", "", "Navide 新版本", "", ""),
                           "en": ("download", "the", "new Navide version", "", "", "")},
    "app_update.install": {"zh-TW": ("重新啟動 Navide 以安裝", "", "新版本", "", ""),
                          "en": ("restart Navide to install", "the", "new version", "", "", "")},
    "app_update.settings": {"zh-TW": ("修改", "", "Navide 的更新設定", "", ""),
                           "en": ("change", "the", "Navide update settings", "", "", "")},
    "app_update.channel_beta": {"zh-TW": ("把", "", "Navide 更新頻道", "改成測試版", ""),
                               "en": ("switch", "the", "Navide update channel", "", " to Beta", "")},
    "tab.reorder": {"zh-TW": ("重新排列", "", "分頁", "", ""),
                   "en": ("reorder", "the", "tabs", "", "", "")},
    "window.detach_group": {"zh-TW": ("把", "個", "分頁", "移到自己的視窗", ""),
                           "en": ("open", "a", "tab", "tabs", " in a new window", "")},
    "pane.minimize": {"zh-TW": ("把", "個", "分格", "縮到側邊欄", ""),
                     "en": ("minimize", "a", "pane", "panes", " to the sidebar", "")},
    "pane.restore": {"zh-TW": ("從側邊欄還原", "個", "分格", "", ""),
                    "en": ("restore", "a", "pane", "panes", " from the sidebar", "")},
    "pane.collapse": {"zh-TW": ("收合", "個", "分格", "", ""),
                     "en": ("collapse", "a", "pane", "panes", "", "")},
    "pane.expand": {"zh-TW": ("展開", "個", "分格", "", ""),
                   "en": ("expand", "a", "pane", "panes", "", "")},
    "pane.mute": {"zh-TW": ("把", "個", "分格", "的通知靜音", ""),
                 "en": ("mute the notifications of", "a", "pane", "panes", "", "")},
    "pane.unmute": {"zh-TW": ("取消", "個", "分格", "的通知靜音", ""),
                   "en": ("unmute the notifications of", "a", "pane", "panes", "", "")},
    "workspace.pin": {"zh-TW": ("在最近的工作區固定", "個", "工作區", "", ""),
                     "en": ("pin", "a", "workspace", "workspaces", " in the recent list", "")},
    "workspace.unpin": {"zh-TW": ("在最近的工作區取消固定", "個", "工作區", "", ""),
                       "en": ("unpin", "a", "workspace", "workspaces", " in the recent list", "")},
    "workspace.remove": {"zh-TW": ("從最近的工作區移除", "個", "工作區", "", ""),
                        "en": ("remove", "a", "workspace", "workspaces", " from the recent list", "")},
}
_VERBS_WAY = {
    "zh-TW": {("plan.pin", True): "已釘選計畫", ("plan.pin", False): "已取消釘選計畫",
              ("plan.archive", True): "已封存計畫", ("plan.archive", False): "已取消封存計畫"},
    "en": {("plan.pin", True): "Pinned plans", ("plan.pin", False): "Unpinned plans",
           ("plan.archive", True): "Archived plans", ("plan.archive", False): "Unarchived plans"},
}
#: Names Navide gives what has none of its own (an item's ``label_key``).
_NAMES = {
    "zh-TW": {"default_account": "預設帳號", "untitled_link": "未命名的分享連結",
              "outside": "外部工具", "unnamed": "（未命名）",
              "note_pos": "第 {n} 則留言", "todo_pos": "第 {n} 個待辦", "same_name": "有同名項目",
              "pane_hint": "分格「{name}」", "next_run_hint": "下次執行：{time}",
              "developer_account": "開發者帳號", "developer_application": "開發者申請", "developer_publish": "發布外掛的權限，命名空間 {id}",
              "developer_key_new": "新的金鑰", "developer_key_replace": "取代目前的金鑰，舊金鑰會失效",
              "cloud_account": "Navide Cloud 帳號 {id}", "detected_deploy": "偵測到的部署指令"},
    "en": {"default_account": "Default account", "untitled_link": "Untitled share link",
           "outside": "An outside tool", "unnamed": "(untitled)",
           "note_pos": "note {n}", "todo_pos": "todo {n}", "same_name": "another has this name",
           "pane_hint": "pane \u201c{name}\u201d", "next_run_hint": "next run: {time}",
           "developer_account": "Developer account", "developer_application": "Developer application", "developer_publish": "Rights to publish plugins, namespace {id}",
           "developer_key_new": "A new key", "developer_key_replace": "Replaces the current key; the old key stops working",
           "cloud_account": "Navide Cloud account {id}", "detected_deploy": "Detected deploy command"},
}
_DETAIL = {
    "zh-TW": {
        "new_name": "新名稱：{v}", "clear_name": "清除名稱", "new_value": "新的值：{v}", "on": "開啟",
        "off": "關閉", "new_text": "新內容：{v}", "current_text": "內容：{v}", "new_order": "新順序：{v}",
        "by_quota": "依剩餘額度", "days": "延長 {v} 天", "place_of": "移到「{v}」的位置",
        "with_hint": "{v}（{h}）",
        # A schedule, in the Schedule panel's words.
        "action_message": "新的動作：傳送指令給分格「{v}」", "action_message_any": "新的動作：傳送指令給分格",
        "action_pipeline": "新的動作：啟動 Pipeline「{v}」", "action_pipeline_any": "新的動作：啟動 Pipeline",
        "action_text": "新的指令內容：{v}", "when": "新的時間：{v}", "until": "結束時間：{v}",
        "enable": "啟用這個排程", "disable": "停用這個排程", "max_runs": "每日上限：{v} 次",
        "every_minutes": "每 {n} 分鐘", "every_hours": "每 {n} 小時", "daily_at": "每天 {time}",
        "weekly_at": "每{days} {time}", "day_separator": "、", "once_at": "只跑一次，{time}",
        "days_of_week": ("週一", "週二", "週三", "週四", "週五", "週六", "週日"),
        "action_commander": "新的動作：傳送指令給指揮", "action_evolve": "新的動作：自我優化",
        "action_ship_digest": "新的動作：上線紀錄摘要", "action_task": "新的任務：{v}",
        "catch_up": "錯過時：{v}", "catch_up_once": "補一次", "catch_up_skip": "跳過",
        "max_runs_default": "每日上限：依設定", "timeout": "每次最長執行 {v} 分鐘",
        "heavy_on": "標為重工作", "heavy_off": "不標為重工作", "until_clear": "不設結束時間",
        "anchor": "從 {time} 起算",
        "remote_workspace": "工作區：{v}", "remote_org": "來自其他組織：{v}",
        "block_hint": "要封鎖這台裝置，回覆「封鎖 {v}」。",
        "pair_code": "配對碼：{v}（兩台裝置顯示的數字相同才允許）",
        "fingerprint": "金鑰指紋：{v}", "device_ref": "裝置 ID：{v}",
    },
    "en": {
        "new_name": "New name: {v}", "clear_name": "Clear the name", "new_value": "New value: {v}", "on": "On",
        "off": "Off", "new_text": "New text: {v}", "current_text": "Text: {v}", "new_order": "New order: {v}",
        "by_quota": "By quota left", "days": "Extend by {v} days", "place_of": "Move to where \u201c{v}\u201d is",
        "with_hint": "{v} ({h})",
        "action_message": "New action: Send an instruction to pane \u201c{v}\u201d",
        "action_message_any": "New action: Send an instruction to a pane",
        "action_pipeline": "New action: Start pipeline \u201c{v}\u201d", "action_pipeline_any": "New action: Start a pipeline",
        "action_text": "New instruction: {v}", "when": "New time: {v}", "until": "End time: {v}",
        "enable": "Enable this schedule", "disable": "Disable this schedule", "max_runs": "Daily limit: {v} runs",
        "every_minutes": "Every {n} min", "every_hours": "Every {n} h", "daily_at": "Daily at {time}",
        "weekly_at": "Every {days} at {time}", "day_separator": ", ", "once_at": "Once, at {time}",
        "days_of_week": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
        "action_commander": "New action: Send an instruction to the commander",
        "action_evolve": "New action: Self-evolution", "action_ship_digest": "New action: Shipped Log digest",
        "action_task": "New task: {v}",
        "catch_up": "If missed: {v}", "catch_up_once": "Run once", "catch_up_skip": "Skip",
        "max_runs_default": "Daily limit: as in Settings", "timeout": "Each run may take up to {v} min",
        "heavy_on": "Marked heavy", "heavy_off": "Not marked heavy", "until_clear": "No end time",
        "anchor": "Counting from {time}",
        "remote_workspace": "Workspace: {v}", "remote_org": "From another organization: {v}",
        "block_hint": "To block this device, reply \u201cblock {v}\u201d.",
        "pair_code": "Pairing code: {v} (allow only if both devices show the same digits)",
        "fingerprint": "Key fingerprint: {v}", "device_ref": "Device ID: {v}",
    },
}

NAME_MAX = 80
#: Longer than any chat message: where the search for a line's cut starts.
CUT_PROBE_MAX = 65536
#: Bidirectional overrides and isolates: they can reorder what a card shows.
_BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))


#: Letters that draw as nothing (Hangul and Braille fillers): spaces on a card.
_FILLERS = frozenset("\u115f\u1160\u2800\u3164\uffa0")


_FOR_A_CHAT: ContextVar[bool] = ContextVar("words_for_a_chat", default=False)


@contextmanager
def for_a_chat() -> Iterator[None]:
    """While words are put together for a chat: one too long is masked before
    it is cut, by the rules a chat's text goes by and its switches. What they
    mask nothing in is cut as anywhere else."""
    token = _FOR_A_CHAT.set(True)
    try:
        yield
    finally:
        _FOR_A_CHAT.reset(token)


def _masked_and_cut(text: str, limit: int) -> str | None:
    """``text`` within ``limit`` where it has something to mask first, never cut
    inside a mask; None: it is cut as it is."""
    from . import mobile_words
    from .channels import redact

    if not _FOR_A_CHAT.get():
        return mobile_words.cut(text, limit)
    masked = redact.redact_outgoing(text)
    if masked == text or len(masked) <= limit:
        return None if masked == text else masked
    end = limit - 1
    at = masked.rfind(redact.REDACTED, 0, end + len(redact.REDACTED) - 1)
    return masked[: at if at >= 0 and at + len(redact.REDACTED) > end else end] + "\u2026"


def clean(text: Any, limit: int | None = NAME_MAX) -> str:
    """A name or value from an agent, a plugin or the user, safe on one card
    line: control and format characters (zero-width ones and bidi overrides
    among them), line and paragraph breaks and blank-looking fillers become
    spaces, runs of space collapse, a Markdown link cannot form (chat
    text is rendered as Markdown), and it is cut to ``limit`` characters (None: kept whole)."""
    out = []
    for ch in str(text if text is not None else ""):
        if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") or ord(ch) in _BIDI or ch in _FILLERS:
            out.append(" ")
        else:
            out.append(ch)
    # A visible space, not an invisible one: "](" never reaches the chat.
    flat = " ".join("".join(out).split()).replace("](", "] (")
    if limit is None or len(flat) <= limit:
        return flat
    masked = _masked_and_cut(flat, limit)
    return flat[: limit - 1] + "\u2026" if masked is None else masked


#: Detail keys item_text words itself: a setting change, a chat, what tells
#: a same-named item apart.
_WORDED_DETAIL = {"setting", "from", "to", "qualifier", "same_name", "pane", "group_chat", "chat", "chat_kind",
                  "bot"}
_TELL_APART = {
    "zh-TW": {"group": "群組", "direct": "私訊", "chat": "聊天室", "open": "（", "close": "）"},
    "en": {"group": "group", "direct": "DM", "chat": "chat", "open": " (", "close": ")"},
}


def item_text(item: dict[str, Any], lang: str = "") -> str:
    """One item's line: a setting as "name: old → new" in the chat's language,
    a chat as "pane → chat", anything else by its label, with what tells
    same-named ones apart."""
    code = _lang(lang)
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    if detail.get("setting"):
        from .settings_registry import display_name, display_value

        key = str(detail["setting"])
        colon = _GRAMMAR[code]["colon"]
        return (f"{display_name(key, code)}{colon}{clean(display_value(key, _setting_said(detail.get('from')), code))}"
                f" → {clean(display_value(key, _setting_said(detail.get('to')), code))}")
    words = _TELL_APART[code]

    def told(name: str, parts: list[str]) -> str:
        parts = [p for p in parts if p]
        return f"{name}{words['open']}{' · '.join(parts)}{words['close']}" if parts else name

    same = [_NAMES[code]["same_name"]] if detail.get("same_name") else []
    if "chat" in detail:
        kind = words.get(str(detail.get("chat_kind") or ""), "")
        bot = clean(detail.get("bot") or "")
        if clean(detail.get("chat") or ""):
            chat = told(clean(detail["chat"]), [kind, bot] + same)
        else:  # an untitled chat: what kind it is and whose
            chat = told(kind or words["chat"], [bot] + same)
        return f"{clean(detail.get('pane') or detail.get('group_chat') or '')} → {chat}"
    name = clean(item.get("label") or "") or _NAMES[code]["unnamed"]
    return told(name, [clean(detail.get("qualifier") or "")] + same)


#: The namespace a publisher member would publish under.
_NAMESPACE_LINE = {"zh-TW": "命名空間：{ns}", "en": "Namespace: {ns}"}
#: Under a bundled Navide plugin turned off or on: what it is, and how it comes back.
_BUILTIN_PLUGIN_NOTES = {
    "plugin.disable": {"zh-TW": "這是 Navide 內建外掛。停用後可以在「設定 → Navide 外掛」重新啟用。",
                       "en": "This is a plugin built into Navide. It can be turned on again in Settings → Navide Plugins."},
    "plugin.enable": {"zh-TW": "這是 Navide 內建外掛。", "en": "This is a plugin built into Navide."},
}
#: Under a bundled Navide plugin turned off when its secrets were asked to go too.
_BUILTIN_KEEPS_SECRETS = {"zh-TW": "內建外掛的金鑰會保留", "en": "A plugin built into Navide keeps its secrets"}

#: A pairing card that also binds the person's chat: which pane, and who asked.
_BIND_ON_APPROVE = {"zh-TW": "允許後也會把對方的聊天室綁到分格「{pane}」（{asker} 的請求）",
                    "en": "Once allowed, their chat is also bound to the pane \u201c{pane}\u201d ({asker} asked)"}


#: What a setting's new value means, under its line: (key, new value) -> words.
_SETTING_NOTES: dict[tuple[str, Any], dict[str, str]] = {
    ("agentTeam.yolo", True): {"zh-TW": "開啟後，所有 CLI 都不再詢問權限。",
                               "en": "Once on, no CLI asks for permission."},
    ("agentTeam.cliPermission", "force-on"): {"zh-TW": "開啟後，這個 CLI 不再詢問權限。",
                                              "en": "Once on, this CLI no longer asks for permission."},
}
#: A permission setting is fixed into a pane's command when it starts.
_RESTART_NOTE = {"zh-TW": "已開著的分格要重開才會生效。", "en": "Panes already open take it when they restart."}
#: Statistics or crash reports turned on before anything is sent (the window's settings.privacy.not-sent-yet).
_NOT_SENT_YET = {"zh-TW": "Navide 還沒開始接收這些資料，目前不會送出。",
                 "en": "Navide isn't receiving this data yet, so nothing is sent for now."}
_SETTING_ADDED = {"zh-TW": "新增：", "en": "Added: "}


def _setting_said(value: Any) -> Any:
    from . import mobile_words
    from .change_gate import setting_shown
    return setting_shown(value) if _FOR_A_CHAT.get() or mobile_words.as_written() else value


def _setting_note_lines(key: str, old: Any, new: Any, code: str) -> list[str]:
    """What a setting's new value means, under its line."""
    if isinstance(new, list):
        added = [clean(_setting_said(v)) for v in new if not isinstance(old, list) or v not in old]
        return [_SETTING_ADDED[code] + _GRAMMAR[code]["list_sep"].join(added)] if added else []
    base = "agentTeam.cliPermission" if key.startswith("agentTeam.cliPermission.") else key
    lines = [note[code]] if isinstance(new, (bool, str)) and (note := _SETTING_NOTES.get((base, new))) else []
    if base in ("agentTeam.yolo", "agentTeam.cliPermission"):
        lines.append(_RESTART_NOTE[code])
    from .telemetry import turned_on_unsent

    if turned_on_unsent(key, new):
        lines.append(_NOT_SENT_YET[code])
    return lines


def _item_detail_lines(detail: Any, code: str, kind: str) -> list[str]:
    """The lines under an item: a plugin's disclosure, or what would change
    (nothing more when the item's own line already words it)."""
    if not isinstance(detail, dict):
        return []
    # The desktop card's "Open document" button, never a line of the card.
    detail = {k: v for k, v in detail.items() if k != "open_document"}
    if kind == "plugin.action_confirm":
        # The plugin's declared risk and destination: the card's warning box and destination line.
        detail = {k: v for k, v in detail.items() if k not in ("risk", "destination")}
    if detail.get("setting"):
        return _setting_note_lines(str(detail["setting"]), detail.get("from"), detail.get("to"), code)
    if set(detail) == {"namespace"}:
        return [_NAMESPACE_LINE[code].format(ns=clean(detail["namespace"]))]
    if detail.get("bind_pane"):
        return [_BIND_ON_APPROVE[code].format(pane=clean(detail["bind_pane"]), asker=clean(detail.get("asker") or ""))]
    if detail.get("builtin") is True and kind in _BUILTIN_PLUGIN_NOTES:
        # Card-only: a summary never shows an item's detail lines.
        kept = [_BUILTIN_KEEPS_SECRETS[code]] if kind == "plugin.disable" and detail.get("keepsSecrets") else []
        return [_BUILTIN_PLUGIN_NOTES[kind][code], *kept]
    if "capabilities" in detail:
        return capability_lines(detail, code, kind)
    if set(detail) == {"application"} and isinstance(detail["application"], list):
        return _application_lines(detail["application"], code)
    if set(detail) == {"text_lines"} and isinstance(detail["text_lines"], list):
        # What a native dialog showed, line by line, for a consent the Host asks.
        return [line for line in (clean(entry, None) for entry in detail["text_lines"]) if line]
    if set(detail) <= _WORDED_DETAIL:
        return []
    return _detail_lines(detail, code, kind)


#: The developer application's fields on its card, in the Developer page's words.
_APPLICATION_FIELDS = {
    "zh-TW": {"applicant_type": "申請身分", "legal_name": "法定姓名", "display_name": "顯示名稱",
              "contact_email": "聯絡 email", "country": "國家", "intended_namespace": "想使用的命名空間",
              "description": "打算上架的內容", "organization_name": "組織名稱", "organization_id": "組織登記編號",
              "website": "網站", "source_url": "作品或原始碼連結", "needs_native_backend": "需要原生後端",
              "domain": "要驗證的網域"},
    "en": {"applicant_type": "Applying as", "legal_name": "Legal name", "display_name": "Display name",
           "contact_email": "Contact email", "country": "Country", "intended_namespace": "Namespace you want",
           "description": "What you plan to publish", "organization_name": "Organization name",
           "organization_id": "Organization registration number", "website": "Website",
           "source_url": "Work or source code link", "needs_native_backend": "Needs a native backend",
           "domain": "Domain to verify"},
}
_APPLICATION_VALUES = {"zh-TW": {"individual": "個人", "organization": "組織", True: "是", False: "否"},
                       "en": {"individual": "Individual", "organization": "Organization", True: "Yes", False: "No"}}
_APPLICATION_LINE = {"zh-TW": "{label}：{value}", "en": "{label}: {value}"}
#: A field the agent wrote rather than the user, in the Developer form's words.
_BY_AGENT = {"zh-TW": "（由 agent 填寫）", "en": " (Written by an agent)"}


def _application_lines(entries: list[Any], code: str) -> list[str]:
    """One line per field of a developer application: its label, its value
    and, when the agent wrote it, that it did."""
    lines = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("field") not in _APPLICATION_FIELDS[code]:
            continue
        value = entry.get("value")
        if isinstance(value, bool) or (entry["field"] == "applicant_type" and value in _APPLICATION_VALUES[code]):
            shown = _APPLICATION_VALUES[code][value]
        else:
            shown = clean(value, None)
        line = _APPLICATION_LINE[code].format(label=_APPLICATION_FIELDS[code][entry["field"]], value=shown)
        lines.append(line + (_BY_AGENT[code] if entry.get("agent") is True else ""))
    return lines


def _name(item: dict[str, Any], code: str) -> str:
    detail = item.get("detail") if isinstance(item.get("detail"), dict) else {}
    if not item.get("label_key") and not item.get("hint") and set(detail) & _WORDED_DETAIL:
        return item_text(item, code)
    key = item.get("label_key")
    if isinstance(key, str) and "{id}" in _NAMES[code].get(key, ""):
        # What the user sees and types on the Developer page (an account id,
        # a namespace), named as such.
        name = _NAMES[code][key].format(id=clean(item.get("label") or ""))
    elif isinstance(key, str) and key in _NAMES[code]:
        name = _NAMES[code][key]
    else:
        name = clean(item.get("label") or "") or _NAMES[code]["unnamed"]
    return _with_hint(name, item.get("hint"), code)


def _with_hint(text: str, hint: Any, code: str) -> str:
    """``text`` followed by what tells it apart from a same-named one, when
    there is one: something the user sees in the list it comes from."""
    shown = _hint(hint, code)
    return _DETAIL[code]["with_hint"].format(v=text, h=shown) if shown else text


def _hint(hint: Any, code: str) -> str:
    if isinstance(hint, dict) and hint.get("same_name") is True:
        # Same name and nothing the list shows tells them apart.
        return _NAMES[code]["same_name"]
    if isinstance(hint, dict) and isinstance(hint.get("pane"), str) and clean(hint["pane"]):
        return _NAMES[code]["pane_hint"].format(name=clean(hint["pane"]))
    if isinstance(hint, dict) and "next_run" in hint:
        when = _time(hint["next_run"]) if _is_ms(hint["next_run"]) else ""
        return _NAMES[code]["next_run_hint"].format(time=when) if when else ""
    if isinstance(hint, dict):
        n, of = hint.get("pos"), hint.get("of")
        if isinstance(n, int) and not isinstance(n, bool) and f"{of}_pos" in _NAMES[code]:
            return _NAMES[code][f"{of}_pos"].format(n=n)
        return ""
    return clean(hint or "")


def _value(value: Any, code: str) -> str:
    if isinstance(value, bool):
        return _DETAIL[code]["on" if value else "off"]
    if isinstance(value, dict):
        key = value.get("label_key")
        name = _NAMES[code].get(key, "") if isinstance(key, str) else clean(value.get("label") or "")
        return _with_hint(name, value.get("hint"), code) if name else ""
    return clean(value, None)


def _leaves(value: Any, code: str) -> list[str]:
    """The values in ``value``, without the names they are filed under."""
    if isinstance(value, dict):
        return [leaf for v in value.values() for leaf in _leaves(v, code)]
    if isinstance(value, (list, tuple)):
        return [leaf for v in value for leaf in _leaves(v, code)]
    if value is None or value == "":
        return []
    if isinstance(value, bool):
        return [_DETAIL[code]["on" if value else "off"]]
    return [clean(value, None)]


def _detail_lines(detail: dict[str, Any], code: str, kind: str = "") -> list[str]:
    """The new value a change asks for, one localized line per known key.
    Anything without wording of its own still shows, as its values only, so
    nothing a change asks for is hidden from whoever approves it."""
    lines, rest = _worded(detail, code, kind)
    leaves = _leaves(rest, code)
    if leaves:
        lines.append(clean(" \u00b7 ".join(leaves), None))
    return lines


def unworded(detail: dict[str, Any], kind: str = "") -> list[str]:
    """The keys of ``detail`` (dotted, for nested ones) that have no wording
    of their own and would show as bare values."""
    _, rest = _worded(detail, "en", kind)

    def paths(value: Any, prefix: str) -> list[str]:
        if isinstance(value, dict) and value:
            return [p for k, v in value.items() for p in paths(v, f"{prefix}.{k}" if prefix else str(k))]
        return [prefix]

    return sorted(paths(rest, "")) if rest else []


def _worded(detail: dict[str, Any], code: str, kind: str) -> tuple[list[str], dict[str, Any]]:
    """The lines for every key that has wording, and what is left over."""
    d = _DETAIL[code]
    lines: list[str] = []
    rest = dict(detail)
    if kind == "scheduler.update":
        lines.extend(_schedule_lines(rest, code))
    # The desktop card's "Open document" button, never a line of the card.
    rest.pop("open_document", None)
    if "new_name" in rest:
        name = clean(rest.pop("new_name"), None)
        lines.append(d["new_name"].format(v=name) if name else d["clear_name"])
    if "new_value" in rest:
        lines.append(d["new_value"].format(v=_value(rest.pop("new_value"), code)))
    if "new_text" in rest:
        lines.append(d["new_text"].format(v=clean(rest.pop("new_text"), None)))
    if "current_text" in rest:
        text = clean(rest.pop("current_text"), None)
        lines.append(d["current_text"].format(v=_with_hint(text, rest.pop("current_hint", None), code)))
    if "new_order" in rest:
        order = [name for name in (_value(v, code) for v in rest.pop("new_order") or []) if name]
        text = " \u2192 ".join(order)
        lines.append(d["new_order"].format(v=clean(text, None)) if order else d["by_quota"])
    if isinstance(rest.get("days"), int) and not isinstance(rest.get("days"), bool):
        lines.append(d["days"].format(v=rest.pop("days")))
    if "place_of" in rest:
        lines.append(d["place_of"].format(v=clean(rest.pop("place_of"))))
    for said in ("pair_code", "fingerprint", "device_ref", "remote_workspace", "remote_org", "block_hint"):
        if rest.get(said):
            lines.append(d[said].format(v=clean(rest.pop(said), None)))
    # The heading says which way a pin or archive goes.
    for said in ("pinned", "archived"):
        if isinstance(rest.get(said), bool):
            rest.pop(said)
    if kind in _FIELD_KINDS:
        # The item's own line already words these (item_text).
        for said in ("pane", "chat", "chat_kind", "bot", "qualifier", "same_name"):
            rest.pop(said, None)
        lines.extend(_field_lines(rest, code))
    if "moves" in rest:
        lines.extend(_moves_line(rest.pop("moves"), code, False))
    return lines, rest


#: Lines a field of a detail reads as, in this order, for the kinds that
#: list their detail field by field (_FIELD_KINDS). A boolean flag field is
#: its line alone.
_FIELDS = {
    # First: a share from another project is marked before anything else on its card.
    "zh-TW": {"share_outside": "這是另一個專案：{v}", "type": "類型：{v}", "action": "匯入後：{v}", "cli": "CLI：{v}", "provider": "供應商：{v}", "command": "指令：{v}",
              "url": "位址：{v}", "env": "環境變數：{v}（值不顯示）", "headers": "標頭：{v}（值不顯示）", "schedule": "排程：{v}",
              "location": "位置：{v}", "workspace": "工作區：{v}", "description": "說明：{v}", "content": "內容：{v}",
              "members": "成員：{v}", "add": "加入：{v}", "remove": "移出：{v}", "receive": "成員收訊方式：{v}",
              "commander": "指揮：{v}", "budget": "每小時預算（tokens）：{v}", "rounds": "主持輪數上限：{v}", "offline": "指揮離線時：{v}",
              "summary_writer": "摘要：{v}", "elsewhere": "其他工作區的分格：{v}", "source": "來源：{v}", "pipeline": "Pipeline：{v}", "chat": "聊天室：{v}",
              "mode": "改成：{v}", "prompts": "Prompt 技能：{v}", "mcp": "MCP 伺服器：{v}", "skills": "技能：{v}",
              "memory": "指示檔：{v}", "env_values": "環境變數：{v}", "keys_dropped_program": "改了要執行的程式，原本存的 {v} 項金鑰不會帶過去；要用的話請在這台電腦的 Navide 重新填。",
              "keys_dropped_destination": "改了連線的位址，原本存的 {v} 項金鑰不會帶過去；要用的話請在這台電腦的 Navide 重新填。",
              "keys_dropped_neighbours": "旁邊的設定改了，原本存的 {v} 項金鑰不會帶過去；要用的話請在這台電腦的 Navide 重新填。",
              "keys_dropped_unstored": "有 {v} 項金鑰沒有存過，不會儲存；要用的話請在這台電腦的 Navide 填入。",
              "hidden_args": "第 {v} 個參數的值不顯示", "publisher": "發佈者：{v}",
              "version": "版本：{v}", "folder": "資料夾：{v}", "plugin_source": "來源：{v}", "turn": "改成：{v}", "uninstall_members": "一併解除安裝：{v}",
              "keep_members": "保留：{v}", "code_id": "公開測試代碼：#{v}", "duty": "職責：{v}", "account": "帳號：{v}", "model": "模型：{v}", "effort": "推理強度：{v}", "body_pane": "當成指揮官的分格：{v}", "shipped_line": "上線說明：{v}", "detected_at": "時間：{v}", "masked_keys": "已遮掉 {v} 項金鑰，匯入的人要自己補上。", "unattended_warning": "外部送來的訊息會直接讓 agent 開工，不會先問你。",
              "public_warning": "任何拿到網址的人都能填寫並觸發。", "network_warning": "這個外掛可以連到任何網站。",
              "notify_warning": "這個外掛可以把訊息送進 agent。", "resume": "會恢復：{v}",
              "also_resume": "也會恢復你自己停掉的：{v}", "current_version": "目前版本：{v}", "update_settings": "{v}",
              "old_order": "原本：{v}", "beta_warning": "beta 版沒有經過完整驗證，可能比較不穩定。",
              "recent_note": "只會從最近的工作區清單移除，資料夾和裡面的檔案都不會動。", "resume_note": "把各開關恢復成停止前的狀態，並重新啟用這次停止的 Navide 外掛。",
              "reload_note": "如果在你核准前權限或背景程式有變動，就不會重新載入。", "folder_note": "只從 Navide 移除，資料夾和裡面的檔案都會留在電腦上。",
              "leave_note": "已安裝的版本會保留，但不會再收到新的測試版。", "revoke_note": "之後沒有人能再用它加入；已加入的測試者保有存取權。",
              "promote_note": "會把這個版本送進 Navide 市集審核；通過後所有人都能從市集安裝。",
              "share_days": "有效期限：{v} 天", "share_login": "開啟的人要先登入",
              "share_no_login": "不用登入：拿到網址的人都能開啟", "share_to_chat": "也會把連結傳到這個分格綁定的私訊"},
    "en": {"share_outside": "This is another project: {v}", "type": "Type: {v}", "action": "On import: {v}", "cli": "CLI: {v}", "provider": "Provider: {v}",
           "command": "Command: {v}", "url": "URL: {v}", "env": "Environment variables: {v} (values hidden)",
           "headers": "Headers: {v} (values hidden)", "schedule": "Schedule: {v}", "location": "Location: {v}",
           "workspace": "Workspace: {v}", "description": "Description: {v}", "content": "Content: {v}",
           "members": "Members: {v}", "add": "Add: {v}", "remove": "Remove: {v}",
           "receive": "What each member receives: {v}", "commander": "Commander: {v}",
           "budget": "Hourly budget (tokens): {v}", "rounds": "Rounds per moderated segment: {v}",
           "offline": "When the commander is offline: {v}", "summary_writer": "Summary: {v}",
           "elsewhere": "Panes in another workspace: {v}", "source": "Source: {v}",
           "pipeline": "Pipeline: {v}", "chat": "Chat: {v}", "mode": "Change to: {v}", "prompts": "Prompts: {v}",
           "mcp": "MCP servers: {v}", "skills": "Skills: {v}", "memory": "Instruction files: {v}",
           "env_values": "Environment variables: {v}", "keys_dropped_program": "The program to run changed, so the {v} stored keys were not carried over; to use them, enter them again in Navide on this computer.",
           "keys_dropped_destination": "The address it connects to changed, so the {v} stored keys were not carried over; to use them, enter them again in Navide on this computer.",
           "keys_dropped_neighbours": "Other settings beside them changed, so the {v} stored keys were not carried over; to use them, enter them again in Navide on this computer.",
           "keys_dropped_unstored": "{v} keys had no stored value, so they were not saved; to use them, enter them in Navide on this computer.",
           "hidden_args": "hidden_args", "publisher": "Publisher: {v}",
           "version": "Version: {v}", "folder": "Folder: {v}", "plugin_source": "Source: {v}", "turn": "Change to: {v}",
           "uninstall_members": "Also uninstall: {v}", "keep_members": "Keep: {v}",
           "code_id": "Public test code: #{v}", "duty": "Duty: {v}", "account": "Account: {v}", "model": "Model: {v}", "effort": "Effort: {v}", "body_pane": "Pane that becomes the commander: {v}", "shipped_line": "What shipped: {v}", "detected_at": "Time: {v}", "masked_keys": "{v} keys were masked; whoever imports it adds them back.",
           "unattended_warning": "Messages sent from outside start the agent right away, without asking you.",
           "public_warning": "Anyone who has the URL can fill in the form and trigger it.",
           "network_warning": "This plugin can connect to any website.",
           "notify_warning": "This plugin can send messages into agents.",
           "resume": "Will resume: {v}", "also_resume": "Also resumes the ones you stopped yourself: {v}",
           "current_version": "Current version: {v}", "update_settings": "{v}", "old_order": "Before: {v}",
           "beta_warning": "Beta builds are not fully tested and may be less stable.",
           "recent_note": "Only the entry leaves the recent list: the folder and its files are not touched.",
           "resume_note": "Puts the switches back as they were and enables the Navide plugins this stop disabled.",
           "reload_note": "If its permissions or background program change before you approve, it is not reloaded.",
           "folder_note": "Only removed from Navide: the folder and its files stay on this computer.",
           "leave_note": "The installed build stays, but you will get no new test builds.",
           "revoke_note": "No one new can join with it; testers who already joined keep their access.",
           "promote_note": "Sends this version to Navide Marketplace review; once approved, anyone can install it "
                           "from the Marketplace.",
           "share_days": "Opens for: {v} days", "share_login": "Viewers must sign in to open it",
           "share_no_login": "No sign-in: anyone with the link can open it",
           "share_to_chat": "The link is also sent to the direct chat bound to this pane"},
}
#: Fixed values a detail field can carry, in the window's words.
_VALUES = {
    "zh-TW": {
        "mode": {"off": "關閉", "notify": "通知我", "auto": "自動切換"},
        "offline": {"free": "回到自由討論", "ask": "請我另選指揮"},
        "receive": {"all": "收所有訊息", "mention": "只收 @ 點名"},
        "source": {"webhook": "Webhook", "github": "GitHub", "form": "表單"},
        "type": {"prompts": "Prompt 技能", "mcp": "MCP 伺服器", "skills": "技能", "memory": "指示檔"},
        "action": {"create": "新增", "overwrite": "會覆蓋現有的", "skip": "無法匯入"},
        "label": {"bundle": "設定包", "resume_all": "所有第三方 Navide 外掛",
                  "code": "邀請碼或公開測試碼（不顯示）", "app_update_settings": "Navide 的更新設定"},
        "update_setting": {"autoCheck": "自動檢查更新", "autoDownload": "自動下載更新", "autoInstallOnQuit": "結束 App 時安裝更新",
                           "notifyOnCheckFailure": "檢查更新持續失敗時提醒我", "retryDownload": "下載失敗時自動重試", "channel": "更新頻道",
                           "checkFailureThreshold": "提醒前的連續失敗次數", "downloadRetryCount": "下載重試次數",
                           "installTimeoutSeconds": "安裝逾時（秒）"},
        "update_settings": {"True": "開啟", "False": "關閉", "stable": "穩定版", "beta": "測試版"},
        "turn": {"True": "開啟", "False": "關閉"},
        "plugin_source": {"marketplace": "已審核", "prerelease": "預覽版（已審核）", "testplace": "測試版，沒有人工審核",
                          "local-signed": "本機檔案，發佈者已簽章，這個版本未經 Navide 審核", "local-unsigned": "本機檔案，未經 Navide 審核，未簽章",
                          "developer-unpacked": "本機資料夾"},
    },
    "en": {
        "mode": {"off": "Off", "notify": "Notify me", "auto": "Switch automatically"},
        "offline": {"free": "Return to free discussion", "ask": "Ask me to pick another commander"},
        "receive": {"all": "Every message", "mention": "@-mentions only"},
        "source": {"webhook": "Webhook", "github": "GitHub", "form": "Form"},
        "type": {"prompts": "Prompts", "mcp": "MCP servers", "skills": "Skills", "memory": "Instruction files"},
        "action": {"create": "New", "overwrite": "Overwrites what is here", "skip": "Cannot be imported"},
        "label": {"bundle": "Settings bundle", "resume_all": "Every third-party Navide plugin",
                  "code": "Invite or public test code (not shown)", "app_update_settings": "Navide update settings"},
        "update_setting": {"autoCheck": "Automatically check for updates",
                           "autoDownload": "Automatically download updates",
                           "autoInstallOnQuit": "Install updates when you quit",
                           "notifyOnCheckFailure": "Tell me when update checks keep failing",
                           "retryDownload": "Retry failed downloads", "channel": "Update channel",
                           "checkFailureThreshold": "Failed checks before reminding",
                           "downloadRetryCount": "Download retries",
                           "installTimeoutSeconds": "Install timeout (seconds)"},
        "update_settings": {"True": "On", "False": "Off", "stable": "Stable", "beta": "Beta"},
        "turn": {"True": "On", "False": "Off"},
        "plugin_source": {"marketplace": "Reviewed", "prerelease": "Pre-release (reviewed)",
                          "testplace": "Test build, not reviewed by a person",
                          "local-signed": "Local file, signed by its publisher; this version not reviewed by Navide",
                          "local-unsigned": "Local file, not reviewed by Navide, unsigned",
                          "developer-unpacked": "Local folder"},
    },
}
#: Kinds whose item label is a fixed value, read through _VALUES[field].
_LABEL_VALUES = {"failover.policy": "mode", "share.export": "label", "plugin.resume_all": "label",
                 "testplace.join": "label", "app_update.settings": "label", "app_update.channel_beta": "label"}
#: Kinds whose detail is read through _FIELDS (gated_admin_tools,
#: gated_system_tools, plugin_admin_tools, window_admin_tools).
_FIELD_KINDS = frozenset({"account.add", "account.delete", "mcp_server.add", "mcp_server.update", "mcp_server.command", "mcp_server.enable", "mcp_server.disable", "memory.update", "memory.restore", "skill.create", "skill.update", "skill.delete", "skill.migrate", "skill.restore", "group_chat.create", "commander.create", "ship_log.detection_confirm", "ship_log.detection_dismiss", "group_chat.update", "group_chat.members", "group_chat.delete", "execution.enable", "execution.disable", "execution.remove", "webhook.create", "webhook.create_unguarded", "webhook.enable", "webhook.disable", "webhook.attended", "webhook.unattended_on", "webhook.rotate", "channel.remove", "failover.policy", "share.create", "share.rekey", "share.export", "share.import", "share.import_command", "plugin.resume_all", "plugin.network_on", "plugin.network_off", "plugin.prerelease", "plugin.notify_agents_on", "plugin.notify_agents_off", "plugin.restart", "plugin_pack.remove", "plugin_dev.reload", "plugin_dev.remove", "testplace.join", "testplace.leave", "testplace.code_revoke", "testplace.promote", "app_update.download", "app_update.install", "app_update.settings", "app_update.channel_beta", "tab.reorder", "window.detach_group", "pane.minimize", "pane.restore", "pane.collapse", "pane.expand", "pane.mute", "pane.unmute", "workspace.pin", "workspace.unpin", "workspace.remove"})
#: What a masked value reads as (mcp_settings.REDACTED_SECRET).
REDACTED = "***"


def _labelled(items: list[dict[str, Any]], kind: str, code: str) -> list[dict[str, Any]]:
    """Items whose label is a fixed value, with that value in the window's words."""
    field_name = _LABEL_VALUES.get(kind)
    if not field_name:
        return items
    words = _VALUES[code].get(field_name, {})
    return [{**item, "label": words.get(str(item.get("label") or ""), item.get("label"))} for item in items]


def _field_lines(rest: dict[str, Any], code: str) -> list[str]:
    """The _FIELDS lines of a detail, popping each field it words."""
    lines = []
    for field_name, template in _FIELDS[code].items():
        value = rest.pop(field_name, None)
        if value is None or value in ("", [], {}):
            continue
        words = _VALUES[code].get(field_name, {})
        if field_name == "hidden_args" and isinstance(value, list):
            lines.append(_hidden_args_line([str(v) for v in value], code))
            continue
        if "{v}" not in template:
            # A flag: its line when set.
            if value is True:
                lines.append(template)
            continue
        if field_name == "env_values" and isinstance(value, dict):
            hidden = _GRAMMAR[code]["value_hidden"]
            value = [f"{clean(k)}={hidden if v in (REDACTED, '') else clean(v, None)}" for k, v in value.items()]
        if field_name == "elsewhere" and isinstance(value, list):
            unknown = _GRAMMAR[code]["unknown_workspace"]
            value = [_GRAMMAR[code]["workspace_pair"].format(pane=clean(pair[0]),
                                                             workspace=clean(pair[1]) if pair[1] else unknown)
                     for pair in value if isinstance(pair, (list, tuple)) and len(pair) == 2]
        if isinstance(value, dict):
            pair = _GRAMMAR[code]["pair"]
            names = _VALUES[code]["update_setting"] if field_name == "update_settings" else {}
            values = [pair.format(key=names.get(k, clean(k)), value=words.get(str(v), clean(v)))
                      for k, v in value.items()]
        else:
            values = [words.get(str(v), clean(v, None)) for v in (value if isinstance(value, list) else [value])]
        line = template.format(v=_GRAMMAR[code]["list_sep"].join(values))
        lines.append(line)
    return lines


def _hidden_args_line(positions: list[str], code: str) -> str:
    g = _GRAMMAR[code]
    if len(positions) == 1:
        return g["hidden_args_one"].format(v=positions[0])
    return g["hidden_args_many"].format(first=g["list_sep"].join(positions[:-1]), last=positions[-1])


#: The parts of a schedule change each line words, as the job validator
#: (scheduler.normalize_job) reads them. Workspaces and ids are taken in
#: without being shown: a pane by its name, a pipeline by its name.
_ACTION_SHOWN_AS = frozenset({"kind", "workspace", "pane_id", "pane_name", "commander_id", "text",
                              "pipeline_id", "pipeline_name", "task"})
_TIMING_SHOWN_AS = frozenset({"kind", "every_ms", "anchor_ms", "at", "tz", "days", "at_ms", "in_ms"})


def _schedule_lines(rest: dict[str, Any], code: str) -> list[str]:
    """A schedule change in the Schedule panel's words; what it reads is
    taken out of ``rest``. Workspaces, pane ids and zone names are never shown."""
    d = _DETAIL[code]
    lines: list[str] = []
    if "name" in rest:
        name = clean(rest.pop("name"), None)
        lines.append(d["new_name"].format(v=name) if name else d["clear_name"])
    action = rest.get("action")
    if isinstance(action, dict):
        said = _action_lines(action, code)
        if said is not None:
            rest.pop("action")
            left = {k: v for k, v in action.items() if k not in _ACTION_SHOWN_AS}
            if left:
                rest["action"] = left
            lines.extend(said)
    schedule = rest.get("schedule")
    if isinstance(schedule, dict):
        left = dict(schedule)
        when = _when(schedule, code)
        if when:
            lines.append(d["when"].format(v=when))
            for key in _TIMING_SHOWN_AS:
                left.pop(key, None)
            if _is_ms(schedule.get("anchor_ms")) and schedule.get("kind") == "every":
                lines.append(d["anchor"].format(time=_time(schedule["anchor_ms"])))
        for key in ("until", "until_ms"):
            if key in left:
                given = left.pop(key)
                if given is None:
                    lines.append(d["until_clear"])
                elif _is_ms(given):
                    lines.append(d["until"].format(v=_time(given)))
                else:
                    lines.append(d["until"].format(v=clean(given)))
        rest.pop("schedule")
        if left:
            rest["schedule"] = left
    if isinstance(rest.get("enabled"), bool):
        lines.append(d["enable" if rest.pop("enabled") else "disable"])
    policy = rest.get("policy")
    if isinstance(policy, dict):
        left = dict(policy)
        if "max_runs_per_day" in left:
            runs = left.pop("max_runs_per_day")
            if runs is None:
                lines.append(d["max_runs_default"])
            elif isinstance(runs, int) and not isinstance(runs, bool):
                lines.append(d["max_runs"].format(v=runs))
            else:
                left["max_runs_per_day"] = runs
        if left.get("catch_up") in ("once", "skip"):
            lines.append(d["catch_up"].format(v=d["catch_up_" + left.pop("catch_up")]))
        timeout = left.get("timeout_s")
        if isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0:
            lines.append(d["timeout"].format(v=max(1, -(-left.pop("timeout_s") // 60))))
        if isinstance(left.get("heavy"), bool):
            lines.append(d["heavy_on" if left.pop("heavy") else "heavy_off"])
        rest.pop("policy")
        if left:
            rest["policy"] = left
    return lines


def _action_lines(action: dict[str, Any], code: str) -> list[str] | None:
    """A job's new action, or None for a kind this does not know."""
    d = _DETAIL[code]
    what = action.get("kind")
    if what == "message":
        pane = clean(action.get("pane_name") or "")
        if pane:
            head = d["action_message"].format(v=pane)
        elif action.get("commander_id"):
            head = d["action_commander"]
        else:
            head = d["action_message_any"]
        return [head] + ([d["action_text"].format(v=clean(action["text"], None))] if "text" in action else [])
    if what == "pipeline_start":
        pipeline = clean(action.get("pipeline_name") or "")
        head = d["action_pipeline"].format(v=pipeline) if pipeline else d["action_pipeline_any"]
        return [head] + ([d["action_task"].format(v=clean(action["task"], None))] if "task" in action else [])
    if what in ("evolve", "ship_digest"):
        return [d["action_" + what]]
    return None


def _is_ms(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def _time(ms: Any) -> str:
    import datetime

    try:
        return datetime.datetime.fromtimestamp(float(ms) / 1000).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def _utc_offset(tz: Any) -> str:
    """"UTC+08:00" for a zone name, or "" when there is none or it is unknown."""
    import datetime
    import zoneinfo

    if not isinstance(tz, str) or not tz:
        return ""
    try:
        offset = datetime.datetime.now(zoneinfo.ZoneInfo(tz)).utcoffset()
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return ""
    if offset is None:
        return ""
    minutes = int(offset.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def _when(schedule: dict[str, Any], code: str) -> str:
    """A schedule's timing as the Schedule panel lists it, or "" for one it
    does not know (left for the values-only line)."""
    import time

    d = _DETAIL[code]
    kind = schedule.get("kind")
    at = clean(schedule.get("at") or "")
    if kind == "every" and _is_ms(schedule.get("every_ms")):
        every = int(schedule["every_ms"])
        if every % 3_600_000 == 0:
            return d["every_hours"].format(n=every // 3_600_000)
        return d["every_minutes"].format(n=max(1, every // 60_000))
    if kind in ("daily", "weekly") and at:
        # A zone shows as its offset from UTC, not by its name.
        offset = _utc_offset(schedule.get("tz"))
        at = _DETAIL[code]["with_hint"].format(v=at, h=offset) if offset else at
    if kind == "daily" and at:
        return d["daily_at"].format(time=at)
    if kind == "weekly" and at and isinstance(schedule.get("days"), list):
        names = d["days_of_week"]
        days = [names[n - 1] for n in sorted({n for n in schedule["days"]
                                              if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 7})]
        if days:
            return d["weekly_at"].format(days=d["day_separator"].join(days), time=at)
    if kind == "once":
        if _is_ms(schedule.get("at_ms")):
            return d["once_at"].format(time=_time(schedule["at_ms"]))
        if _is_ms(schedule.get("in_ms")):
            return d["once_at"].format(time=_time(time.time() * 1000 + float(schedule["in_ms"])))
    return ""


#: The disclosure summary clauses as the install card words them (pluginDisclosure.summary
#: in the renderer's zh-TW and en-US locales), for a plugin card in a chat.
_CAPS = {
    "zh-TW": {
        "nativeBackend": "附帶原生程式（在沙盒裡執行）",
        "files.read": "讀取你專案裡的檔案，並在專案開啟時收到通知",
        "files.readWrite": "讀寫你專案裡的檔案，並在專案開啟時收到通知",
        "shell.allowlist": "執行指令：{executables}",
        "shell.full": "執行任何指令",
        "networkViaShell": "可以透過這些指令連到遠端",
        "agentEvents": "接收 Host 的分格、Plan、pipeline 與排程事件（只有名稱與狀態）：{events}",
        "pluginCalls": "呼叫這些 Navide 外掛：{plugins}",
        "api": "讓其他 Navide 外掛呼叫它的 {count} 個方法",
        "pipelineNodes": "新增 {count} 個 pipeline 步驟；由 agent、排程或 webhook 啟動的 pipeline 也會執行這些步驟",
        "aiCli": "啟動 AI CLI 工作階段並讀取其輸出；可以開啟和關閉 AI 分格，並交給它們任務",
        "web": "可開啟並瀏覽任何網站；網站登入資料會儲存在本機；agent 會使用你在此 Navide 外掛中的登入身分（可代你在網頁上發送請求），並可讀取它開啟的所有網頁內容與登入狀態；你接手後，頁面內已經在跑的 agent 腳本要重新載入才會停止；交給 agent 操作的網頁，此 Navide 外掛本身也能在其中執行腳本並讀取內容與登入狀態；可同時開啟多個網頁，每個網頁都會占用記憶體。",
        "agents": "可看到這個專案裡的 agent 分格、哪個分格開了哪個、訊息的送達紀錄（不含內容）與 session 清單（不含對話內容）",
        "agentMessages": "可讀取這個專案裡 agent 之間訊息的完整內文，內文可能包含程式碼、檔案內容或機密",
        "agentNotify": "在你於設定開啟後，可以通知這個專案的 agent 分格；通知是資料，不會當成指令",
        "agentConfirm": "可以在電腦上請你確認它要執行的動作",
        "groupChat": "可以建立群組對話並擔任主持人：讀取這些群組裡的完整對話、替成員排發言順序、把說明和提醒送給群組裡的 AI。只能操作它自己建立的群組。",
        "gitAccounts": "在你逐一允許每個帳號後，可以用你在 Navide 儲存的 Git 帳號推送與拉取；請求由 Navide 代發，看不到 token",
        "share": "可以透過你的 Navide Cloud 帳號發佈這個專案的計畫文件，並把連結貼到你的聊天；每次發佈前 Navide 都會先問你，並顯示憑證掃描的結果",
        "channelAdapters": "可以代你收發 {platforms} 的訊息：把聊天訊息送進你綁定的 agent 分格，也會讀到這些分格回覆的內容。這些聊天裡由它判斷是誰在說話，所以權限請求不能在這些聊天裡核准。bot 的 token 會送到：{hosts}",
        "secrets": "Navide 外掛會在本機加密保存它自己的金鑰，Navide 不會上傳、不會顯示",
        "ui": "顯示自己的畫面",
        "agentTools": "提供 agent 可呼叫的工具（唯讀 {read} 個、寫入 {write} 個）",
        "network": "它的畫面（view）可以連到：{hosts}",
        "networkBackend": "它的後端可以透過 Navide 連到：{hosts}",
        "noPermissions": "沒有宣告任何權限",
        "noDisclosure": "這個套件沒有權限說明，無法列出它能做什麼"
    },
    "en": {
        "nativeBackend": "Ships native code (runs in a sandbox)",
        "files.read": "Reads files in your project and is told when it opens",
        "files.readWrite": "Reads and writes files in your project and is told when it opens",
        "shell.allowlist": "Runs commands: {executables}",
        "shell.full": "Runs any command",
        "networkViaShell": "Can reach remote hosts through those commands",
        "agentEvents": "Receives Host events about your panes, plans, pipelines and schedules (names and states only): {events}",
        "pluginCalls": "Calls these Navide plugins: {plugins}",
        "api": "Lets other Navide plugins call {count} of its methods",
        "pipelineNodes": "Adds {count} pipeline step(s); pipelines started by an agent, a schedule or a webhook run them too",
        "aiCli": "Starts AI CLI sessions and reads their output; can open and close AI panes and give them tasks",
        "web": "Can open and browse any website; site sign-ins are kept on this computer; agents use your sign-ins in this Navide plugin (they can send requests on websites for you) and can read every page it opens and its sign-in state; after you take over, agent scripts already running in a page stop only when you reload it; while you let agents drive a page, this Navide plugin itself can also run scripts in it and read it and its sign-in state; it can open many web pages at once, and each one uses memory.",
        "agents": "Sees your agent panes in this project, which pane opened which, message delivery records (not what was said) and the session list (no conversation content)",
        "agentMessages": "Reads the full text of messages between your agents in this project, which can contain code, file contents or secrets",
        "agentNotify": "Can send notifications to the agent panes of this project once you turn it on in Settings; they arrive as data, never as instructions",
        "agentConfirm": "Can ask you to confirm its actions on this computer",
        "groupChat": "Can create group chats and moderate them: read everything said in those chats, set who speaks next, and send notes and reminders to the AIs in them. Only chats it created.",
        "gitAccounts": "Can push and pull with the Git accounts you saved in Navide, after you allow each account; Navide sends the requests, so it never sees the token",
        "share": "Can publish plan documents of this project through your Navide Cloud account and post their links to your chats; Navide asks you before every publish and shows what its credential scan found",
        "channelAdapters": "Can send and receive {platforms} messages on your behalf: it delivers chat messages to the agent panes you bind and reads what those panes post back. It decides who is speaking in those chats, and permission requests cannot be approved from them. Its bot tokens are sent to: {hosts}",
        "secrets": "Keeps its own API keys and tokens encrypted on this computer; Navide never uploads or shows them",
        "ui": "Shows its own views",
        "agentTools": "Offers tools agents can call ({read} read-only, {write} writing)",
        "network": "Its views can connect to: {hosts}",
        "networkBackend": "Its backend can connect, through Navide, to: {hosts}",
        "noPermissions": "Declares no permissions",
        "noDisclosure": "This package has no permission list, so what it can do is not shown"
    }
}
_RISK = {"zh-TW": {"label": "風險：{level}", "low": "低", "medium": "中", "high": "高", "highest": "最高"},
         "en": {"label": "Risk: {level}", "low": "Low", "medium": "Medium", "high": "High", "highest": "Highest"}}
_LOCAL_PATH = {"zh-TW": "檔案：{path}", "en": "File: {path}"}


#: Every permission the card has no words for, on one line.
_OTHER_CAPS = {"zh-TW": "其他權限：另有 {n} 項無法辨識，按「執行」也會一併同意",
               "en": "Other permissions: {n} more that can't be shown here; going ahead agrees to them too"}
#: A developer folder's reload that loads a changed permission set.
_NEW_PERMISSIONS = {"zh-TW": "這次重新載入會給它新的權限。", "en": "This reload gives it new permissions."}
#: The same, said after an instruction of the user's carried it out.
_GAVE_PERMISSIONS = {"zh-TW": "這次重新載入給了它新的權限：", "en": "This reload gave it new permissions:"}
#: A developer folder another program wrote into Navide's list.
_UNTRUSTED_FOLDER = {"zh-TW": "這個資料夾是其他程式加進來的，Navide 還沒信任過它。",
                     "en": "Another program added this folder; Navide has not trusted it yet."}
#: Which developer folder a reload loads.
_FOLDER = {"zh-TW": "資料夾：{path}", "en": "Folder: {path}"}
#: A local file with no signature Navide can check.
_UNSIGNED = {"zh-TW": "沒有簽章，無法確認是誰發布的", "en": "Not signed: who published it can't be confirmed"}
#: A version the Marketplace lists no permissions for.
_UNLISTED = {"zh-TW": "拿不到這一版的權限清單", "en": "This version's permissions couldn't be listed"}
#: The installed plugin of the same id the change puts another package in place of.
_REPLACES = {"zh-TW": "會取代目前安裝的 {name}（來源：{source}）", "en": "Replaces the installed {name} (from {source})"}
_REPLACED_SOURCE = {"zh-TW": {"local": "本機檔案", "marketplace": "Navide 市集"},
                    "en": {"local": "a local file", "marketplace": "the Navide Marketplace"}}
#: A local-file version installed but waiting for a restart, which the change takes the place of.
_REPLACES_STAGED = {"zh-TW": "會取代等待重新啟動才生效的本機檔案版本 {version}",
                    "en": "Replaces the local-file version {version} waiting for a restart"}
#: What heads the card, above everything else: going ahead still goes ahead.
_WARNINGS = {
    "widened": {"zh-TW": "\u26a0\ufe0f 實際的權限比剛才多，這是完整清單",
                "en": "\u26a0\ufe0f It asks for more than the last card listed. This is the full list"},
    "unconfirmed": {"zh-TW": "\u26a0\ufe0f 這個版本的權限沒辦法確認，實際能做的事可能跟清單不同",
                    "en": "\u26a0\ufe0f This version's permissions can't be confirmed: what it can do may differ from the list"},
    "revoked": {"zh-TW": "\u26a0\ufe0f 這個發布者的簽章已被撤銷，無法確認來源",
                "en": "\u26a0\ufe0f This publisher's signature was revoked: where it comes from can't be confirmed"},
}


#: A card's warning box and its buttons, by what the change does (card_warning, card_labels).
_CARD_KINDS = {
    "plugin.network_off": "network_off", "share.revoke": "share_revoke", "share.purge": "share_revoke",
    "account.delete": "account_delete", "channel.remove": "chat_remove", "channel_bot.remove": "chat_remove",
    **dict.fromkeys(("pairing.approve", "device.approve_access", "device.confirm_pairing", "device.rebuild_trust"),
                    "device"),
    **dict.fromkeys(("plugin.web_credential_use", "plugin.web_credential_use_high", "plugin.web_credential_enter"),
                    "web_credential"),
    "mcp_server.add": "mcp_add", "failover.policy": "account_settings", "plugin.action_confirm": "action",
    **{kind: "relax" for kind in _AREA_VERBS if kind.startswith("guard_allow.")},
}
_CARD_TONES = {"network_off": "danger", "share_revoke": "danger", "account_delete": "danger",
               "chat_remove": "danger", "device": "danger", "web_credential": "danger", "mcp_add": "warn",
               "relax": "warn", "account_settings": "warn", "action_high": "danger", "action_medium": "warn"}
#: What the card warns of, in its box (and first on a chat card).
_CARD_WARNING = {
    "network_off": {"zh-TW": "這個外掛之後可以把資料傳到任何網站",
                    "en": "This plugin can then send data to any website"},
    "share_revoke": {"zh-TW": "拿到連結的人會立刻打不開，撤銷後無法復原",
                     "en": "Anyone with the link loses access at once, and this can't be undone"},
    "account_delete": {"zh-TW": "會刪除這個帳號和裡面的資料，無法復原",
                       "en": "Deletes this account and its data; this can't be undone"},
    "chat_remove": {"zh-TW": "之後就不能從這個聊天控制電腦",
                    "en": "You won't be able to control the computer from this chat any more"},
    "device": {"zh-TW": "這台裝置之後可以操作你的電腦", "en": "This device can then operate your computer"},
    "web_credential": {"zh-TW": "會把你存的帳號密碼填進 {site}",
                       "en": "Fills your saved sign-in details in on {site}"},
    "mcp_add": {"zh-TW": "分格之後可以使用這個服務，並把資料送給它",
                "en": "Panes can then use this service and send data to it"},
    "relax": {"zh-TW": "之後同類動作不會再問你", "en": "You won't be asked about actions like this again"},
    "account_settings": {"zh-TW": "會改變帳號設定", "en": "Changes account settings"},
    "action_high": {"zh-TW": "這個外掛的動作可能會改動你的電腦或資料",
                    "en": "This plugin's actions may change your computer or your data"},
    "action_medium": {"zh-TW": "請確認這個外掛要做的事", "en": "Check what this plugin is going to do"},
}
#: A card's buttons: approve, reject, and the approve label for {n} ticked items ("": no count).
_CARD_BUTTONS = {
    "network_off": {"zh-TW": ("取消限制", "保持限制", ""), "en": ("Lift the limit", "Keep the limit", "")},
    "share_revoke": {"zh-TW": ("撤銷 {n} 個連結", "不要撤銷", "撤銷 {n} 個連結"),
                     "en": ("Revoke {n} links", "Don't revoke", "Revoke {n} links")},
    "account_delete": {"zh-TW": ("刪除帳號", "不要刪除", ""), "en": ("Delete account", "Don't delete", "")},
    "chat_remove": {"zh-TW": ("移除", "不要移除", ""), "en": ("Remove", "Don't remove", "")},
    "device": {"zh-TW": ("允許這台裝置", "不要", ""), "en": ("Allow this device", "Don't", "")},
    "web_credential": {"zh-TW": ("允許代填", "不要", ""), "en": ("Allow filling in", "Don't", "")},
    "mcp_add": {"zh-TW": ("新增", "不要", ""), "en": ("Add", "Don't", "")},
    "relax": {"zh-TW": ("放寬", "不要", ""), "en": ("Loosen", "Don't", "")},
    "account_settings": {"zh-TW": ("套用", "不要", ""), "en": ("Apply", "Don't", "")},
    "action": {"zh-TW": ("允許", "不要", ""), "en": ("Allow", "Don't", "")},
}
#: The plugin-declared risk of an action confirmation, and its warning.
_ACTION_RISK = {"high": "action_high", "medium": "action_medium"}


def _first_detail(request: dict[str, Any], key: str) -> str:
    for item in request.get("items") or []:
        detail = item.get("detail") if isinstance(item, dict) and isinstance(item.get("detail"), dict) else {}
        if detail.get(key):
            return str(detail[key])
    return ""


def card_warning(request: dict[str, Any], lang: str = "") -> dict[str, str] | None:
    """The card's warning box: ``{tone, text}``, or None for a card that has none.
    A plugin card's own warnings (widened, unconfirmed, revoked) come first."""
    code = _lang(lang)
    kind = str(request.get("kind") or "")
    first = next(iter(card_warnings(request.get("items") or [], code)), "")
    if first:
        return {"tone": "danger", "text": first.removeprefix("\u26a0\ufe0f").strip()}
    key = _CARD_KINDS.get(kind, "")
    if key == "action":
        key = _ACTION_RISK.get(_first_detail(request, "risk"), "")
    if key not in _CARD_WARNING:
        return None
    site = clean(next((i.get("label") for i in request.get("items") or [] if isinstance(i, dict)), "") or "")
    return {"tone": _CARD_TONES[key], "text": _fill(_CARD_WARNING[key][code], code, site=site)}


def card_labels(request: dict[str, Any], lang: str = "") -> tuple[str, str, str | None]:
    """The card's approve and reject labels for all its items, and the approve
    label with a literal ``{n}`` for a ticked subset (None: it has no count)."""
    code = _lang(lang)
    if request.get("kind") == "folder.start":
        return (*_FOLDER_START["folder.start"][code][3:5], None)
    key = _CARD_KINDS.get(str(request.get("kind") or ""), "")
    if key not in _CARD_BUTTONS:
        return s("approve", code), s("reject", code), None
    approve, reject, counted = _CARD_BUTTONS[key][code]
    n = len(request.get("items") or [])
    return approve.replace("{n}", str(n)), reject, counted or None


def destructive(kind: str) -> bool:
    """A change that deletes or cannot be undone: its approve button is red."""
    return (kind in IRREVERSIBLE_DELETES or kind.rsplit(".", 1)[-1] in ("remove", "delete", "purge")
            or kind == "share.revoke")


def warning_keys(detail: dict[str, Any]) -> list[str]:
    """The warnings a plugin card shows for an item's ``detail``, by key: what
    heads the card (widened, revoked), then the unsigned and unlisted lines.
    The window's request dialog words them from these."""
    keys = [w for w in _WARNINGS if (detail.get("widened") if w == "widened" else detail.get("signature") == w)]
    if detail.get("signature") in ("none", "unverifiable"):
        keys.append("unsigned")
    if detail.get("unlisted"):
        keys.append("unlisted")
    return keys


def card_warnings(items: list[dict[str, Any]], lang: str = "") -> list[str]:
    """The lines a card shows first, once each, for what its items carry."""
    code = _lang(lang)
    details = [i["detail"] for i in items if isinstance(i.get("detail"), dict)]
    found = ({str(d.get("signature")) for d in details} | {"widened" for d in details if d.get("widened")}
             | {"unconfirmed" for d in details if d.get("unconfirmed")})
    return [_WARNINGS[w][code] for w in _WARNINGS if w in found]


#: A permission the listing (the card the user saw first) did not name.
_ADDED = {"zh-TW": "（新增）", "en": " (new)"}


#: A rollback card: how the older version's permissions compare with the installed one's.
_ROLLBACK = {
    "zh-TW": {"delisted": "⚠️ 這個舊版已經不在 Navide 市集上了", "unlisted": "拿不到舊版的權限清單，無法比較差異", "uncompared": "拿不到目前版本的權限清單，無法比較差異",
              "same": "和目前版本的權限相同", "dropped": "（退回後就沒有）"},
    "en": {"delisted": "⚠️ The Navide Marketplace no longer lists this older version",
           "unlisted": "The older version's permissions couldn't be listed, so they can't be compared",
           "uncompared": "The installed version's permissions couldn't be listed, so they can't be compared",
           "same": "The same permissions as the installed version", "dropped": " (gone after the rollback)"},
}


def _clause_line(clause: dict[str, Any], code: str, mark: str = "") -> str | None:
    """One permission clause as a card line, or None when the card has no words for it."""
    key = str(clause.get("key") or "")
    params = dict(clause.get("params") or {})
    if key in ("files", "shell"):
        key = f"{key}.{params.get('access') or params.get('mode') or ''}"
    text = _CAPS[code].get(key)
    if text is None:
        return None
    # Values from the manifest, safe on one card line.
    shown = {k: clean(", ".join(map(str, v)) if isinstance(v, list) else v, None) for k, v in params.items()}
    try:
        return "· " + text.format(**shown) + mark
    except (KeyError, IndexError):
        return "· " + text.split("{")[0].rstrip("：: ") + mark


def capability_lines(detail: dict[str, Any], lang: str = "", kind: str = "") -> list[str]:
    """A plugin item's disclosure (``{capabilities, risk, path?}``) as card lines;
    a rollback's also say how they differ from the installed version's."""
    code = _lang(lang)
    rollback = kind == "plugin.rollback"
    lines: list[str] = [_NEW_PERMISSIONS[code]] if detail.get("new_permissions") else []
    if detail.get("untrusted"):
        lines.append(_UNTRUSTED_FOLDER[code])
    if detail.get("folder"):
        lines.append(_FOLDER[code].format(path=clean(detail["folder"], None)))
    if detail.get("path"):
        lines.append(_LOCAL_PATH[code].format(path=clean(detail["path"], None)))
    replaces = detail.get("replaces") if isinstance(detail.get("replaces"), dict) else {}
    if replaces.get("source") == "staged":
        lines.append(_REPLACES_STAGED[code].format(version=clean(replaces.get("version") or "")))
    elif replaces.get("source") in _REPLACED_SOURCE[code]:
        lines.append(_REPLACES[code].format(name=clean(replaces.get("name") or ""),
                                            source=_REPLACED_SOURCE[code][replaces["source"]]))
    if detail.get("signature") in ("none", "unverifiable"):
        lines.append(_UNSIGNED[code])
    if rollback and detail.get("delisted"):
        lines.append(_ROLLBACK[code]["delisted"])
    if detail.get("unlisted"):
        lines.append(_ROLLBACK[code]["unlisted"] if rollback else _UNLISTED[code])
    elif rollback and detail.get("uncompared"):
        lines.append(_ROLLBACK[code]["uncompared"])
    elif rollback and detail.get("compared") and not detail.get("added") and not detail.get("removed"):
        lines.append(_ROLLBACK[code]["same"])
    level = str(detail.get("risk") or "")
    if level in _RISK[code]:
        lines.append(_RISK[code]["label"].format(level=_RISK[code][level]))
    other = 0
    added = [c for c in detail.get("added") or [] if isinstance(c, dict)]
    for clause in detail.get("capabilities") or []:
        line = _clause_line(clause, code, _ADDED[code] if clause in added else "")
        if line is None:
            # No words for it here: still on the card, counted, without its name.
            other += 1
            continue
        lines.append(line)
    for clause in detail.get("removed") or []:
        line = _clause_line(clause, code, _ROLLBACK[code]["dropped"]) if isinstance(clause, dict) else None
        if line is not None:
            lines.append(line)
    if other:
        lines.append("· " + _OTHER_CAPS[code].format(n=other))
    return lines


# ── records another device synced in (sync_approval_cards) ─────────────────

SYNC_KIND = "sync.approve_incoming"
_SYNC_WHAT = {
    "zh-TW": {"mcp": "MCP 伺服器", "skills": "技能", "skill-files": "技能", "prompts": "提示詞"},
    "en": {"mcp": "MCP server", "skills": "skill", "skill-files": "skill", "prompts": "prompt"},
}
_SYNC_TEXT = {
    "zh-TW": {
        "from": "另一台裝置「{device}」", "from_unknown": "另一台裝置",
        "new": "{who}同步來一個{what}「{name}」，要在這台啟用嗎？",
        "changed": "{who}同步來{what}「{name}」的變更，要在這台套用嗎？",
        "delete": "{who}要刪除{what}「{name}」，要在這台也刪除嗎？",
        "not_displayable": "這一項的內容無法完整顯示。",
        "command": "指令：{v}", "args": "參數：{v}", "env": "環境變數（只列名稱）：{v}",
        "headers": "標頭（只列名稱）：{v}", "transport": "連線方式：{v}", "url": "網址：{v}",
        "cwd": "工作目錄：{v}", "changes": "這次改了：{v}", "files": "檔案：{v} 個",
        "targets": "套用到：{v}", "all_targets": "套用到：所有 CLI", "enabled": "啟用：{v}",
        "skill_md": "SKILL.md 開頭：", "prompt": "內容開頭：", "yes": "是", "no": "否",
        "skill_full": "SKILL.md：", "prompt_full": "內容：",
        "only_first": "只顯示開頭 {n} 行，全文共 {m} 行，完整內容在附件",
        "hidden": "有 {n} 處像金鑰的內容已遮住，完整內容在這台電腦的設定頁。",
        "hidden_one": "有 1 處像金鑰的內容已遮住，完整內容在這台電腦的設定頁。",
        "partial": "部分內容沒有顯示，核准會套用完整內容。",
        "runs": "提醒：核准後會在這台電腦執行這個指令。",
        "executable": "提醒：含可執行檔：{v}",
        "fields": {"command": "指令", "args": "參數", "env": "環境變數", "headers": "標頭",
                   "transport": "連線方式", "url": "網址", "cwd": "工作目錄", "enabled": "啟用"},
    },
    "en": {
        "from": "Your device “{device}”", "from_unknown": "Another device",
        "new": "{who} synced a new {what} “{name}”. Turn it on here?",
        "changed": "{who} synced a change to the {what} “{name}”. Apply it here?",
        "delete": "{who} deleted the {what} “{name}”. Delete it here too?",
        "not_displayable": "This item can't be shown in full.",
        "command": "Command: {v}", "args": "Arguments: {v}", "env": "Environment variables (names only): {v}",
        "headers": "Headers (names only): {v}", "transport": "Transport: {v}", "url": "URL: {v}",
        "cwd": "Working folder: {v}", "changes": "Changes: {v}", "files": "Files: {v}",
        "targets": "For: {v}", "all_targets": "For: every CLI", "enabled": "On: {v}",
        "skill_md": "SKILL.md begins:", "prompt": "It begins:", "yes": "yes", "no": "no",
        "skill_full": "SKILL.md:", "prompt_full": "Text:",
        "only_first": "Only the first {n} of {m} lines are shown; the full text is attached.",
        "hidden": "{n} parts that look like keys are hidden; the settings page on this computer shows them in full.",
        "hidden_one": "1 part that looks like a key is hidden; the settings page on this computer shows it in full.",
        "partial": "Part of this item isn't shown; approving applies all of it.",
        "runs": "Note: once approved, this command runs on this computer.",
        "executable": "Note: contains executable files: {v}",
        "fields": {"command": "command", "args": "arguments", "env": "environment variables",
                   "headers": "headers", "transport": "transport", "url": "URL", "cwd": "working folder",
                   "enabled": "on/off"},
    },
}
#: First lines of SKILL.md or a prompt a card shows.
SYNC_PREVIEW_LINES = 5

#: Where a secret was masked, until ``shown`` puts the card's own word there.
#: A private-use character: ``clean`` keeps it, and no text brings one in.
MASK = "\ue000"
_KEPT = "\ue001"
_HIDDEN = {"zh-TW": "‹已遮蔽›", "en": "‹hidden›"}


def scrub(text: str) -> tuple[str, int]:
    """``text`` with its secrets masked before it goes to a chat, and how many
    spots were: what redact_secret_strict masks (registered secrets, a
    private key block, a credential's JSON or URL query value, ``-k``'s value,
    a long base64 run) and the guard's patterns (``sk-…``, ``--api-key …``,
    ``token=…``, a bearer token, a URL's password). Each spot becomes
    ``MASK``, never nothing. Run on the whole text, after ``clean`` and
    before any cut. Nothing is masked while Guard is off."""
    from .channels import redact, secret_values
    from .guard.engine import redact as mask_patterns

    if not secret_values.on():
        return text.replace(MASK, "").replace(_KEPT, ""), 0
    # A "<redacted>" the text already had is set aside, so only new ones count.
    held = text.replace(MASK, "").replace(_KEPT, "").replace(redact.REDACTED, _KEPT)
    out = mask_patterns(redact.redact_secret_strict(held))
    return out.replace(redact.REDACTED, MASK).replace(_KEPT, redact.REDACTED), out.count(redact.REDACTED)


def shown(text: str, lang: str = "") -> str:
    """``text`` with each masked spot marked in ``lang`` (‹hidden›)."""
    return text.replace(MASK, _HIDDEN[_lang(lang)])


def drop_invisible(text: Any) -> str:
    """``text`` without what draws as nothing (zero-width and other format
    characters, bidi controls, blank fillers): taken out, not made spaces, so
    a key split by them is whole again where the masking looks for it."""
    return "".join(ch for ch in str(text if text is not None else "")
                   if unicodedata.category(ch) != "Cf" and ord(ch) not in _BIDI and ch not in _FILLERS)


def _sync_label(item: dict[str, Any], code: str) -> tuple[str, int]:
    """A synced record's name for its card, masked, and how many spots were."""
    out, n = scrub(clean(drop_invisible(item.get("label") or ""), None))
    return clean(shown(out, code)), n


def _sync_detail(item: dict[str, Any]) -> dict[str, Any]:
    d = (item.get("detail") or {}).get("sync") if isinstance(item.get("detail"), dict) else None
    return d if isinstance(d, dict) else {}


def _sync_head(request: dict[str, Any], code: str) -> list[str]:
    """A synced record's question: the device it came from and what it is,
    after a line saying so when it cannot be shown in full."""
    t = _SYNC_TEXT[code]
    item = (request.get("items") or [{}])[0]
    d = _sync_detail(item)
    device = clean(d.get("device") or "")
    who = t["from"].format(device=device) if device else t["from_unknown"]
    what = _SYNC_WHAT[code].get(str(d.get("scope") or ""), _SYNC_WHAT[code]["mcp"])
    if _GRAMMAR[code]["cjk_spacing"] and what[:1].isascii():
        what = " " + what  # 「一個 MCP 伺服器」: a space before a Latin word, as elsewhere
    change = str(d.get("change") or "new")
    head = [t.get(change, t["new"]).format(who=who, what=what, name=_sync_label(item, code)[0])]
    return [t["not_displayable"], *head] if d.get("displayable") is False else head


def _sync_item_lines(item: dict[str, Any], code: str) -> list[str]:
    """Every field of a synced record that decides what runs here, in full
    (env and header names only), then what to keep in mind. Reminders only:
    nothing here stops an approval."""
    t = _SYNC_TEXT[code]
    d = _sync_detail(item)
    lines: list[str] = []
    # Spots masked on the card, plus those in its text (masked once, in
    # sync_approval_cards, before the text was cut into its first lines).
    hidden = [int(d.get("masked") or 0) + _sync_label(item, code)[1]]

    def masked(value: str) -> str:
        out, n = scrub(value)
        hidden[0] += n
        return shown(out, code)

    if d.get("command"):
        lines.append(t["command"].format(v=masked(clean(drop_invisible(d["command"]), None))))
    if isinstance(d.get("args"), list) and d["args"]:
        # Joined first: "--api-key" and its value are two arguments.
        lines.append(t["args"].format(v=masked(" ".join(clean(drop_invisible(a), None) for a in d["args"]))))
    for key in ("transport", "url", "cwd"):
        if d.get(key):
            lines.append(t[key].format(v=masked(clean(drop_invisible(d[key]), None))))
    for key in ("env", "headers"):
        if isinstance(d.get(key), list) and d[key]:
            lines.append(t[key].format(v=", ".join(clean(n) for n in d[key])))
    if isinstance(d.get("changes"), list) and d["changes"]:
        words = [t["fields"].get(k, clean(k)) for k in d["changes"]]
        lines.append(t["changes"].format(v=", ".join(dict.fromkeys(words))))
    if isinstance(d.get("files"), int):
        lines.append(t["files"].format(v=d["files"]))
    if "targets" in d:
        targets = d.get("targets")
        lines.append(t["targets"].format(v=", ".join(clean(x) for x in targets)) if isinstance(targets, list)
                     else t["all_targets"])
    if isinstance(d.get("enabled"), bool):
        lines.append(t["enabled"].format(v=t["yes"] if d["enabled"] else t["no"]))
    preview = d.get("preview") if isinstance(d.get("preview"), list) else []
    if preview:
        skill = str(d.get("scope")) in ("skills", "skill-files")
        # Its first lines with the whole text attached, or (a chat that takes no
        # file) the whole text here, as many messages as it needs.
        if d.get("attached"):
            lines.append(t["skill_md"] if skill else t["prompt"])
        else:
            lines.append(t["skill_full"] if skill else t["prompt_full"])
        lines.extend("  " + shown(clean(line, None), code) for line in preview if str(line).strip())
        if d.get("attached"):
            lines.append(t["only_first"].format(n=len(preview), m=d.get("total_lines", len(preview))))
    if d.get("command"):
        lines.append(t["runs"])
    if isinstance(d.get("executable"), list) and d["executable"]:
        lines.append(t["executable"].format(v=", ".join(clean(x) for x in d["executable"])))
    if hidden[0]:
        lines.append(t["hidden_one"] if hidden[0] == 1 else t["hidden"].format(n=hidden[0]))
    if hidden[0] or d.get("attached") or d.get("displayable") is False:
        # Cut, masked or not shown in full: once, whichever it is.
        lines.append(t["partial"])
    return lines


#: The error of an item a chat approved after the computer had turned it down.
REJECTED_ELSEWHERE = "rejected-elsewhere"
#: The error of an item a chat approved while the computer, deciding it
#: first, had not finished yet: the chat hears the result once it has.
STILL_WORKING = "still-working"


def decided_elsewhere_text(status: str, lang: str = "", no_record: bool = False) -> str:
    """What a chat whose answer came too late is told once the computer's
    decision is done (``status``: completed, failed or rejected);
    ``no_record``: applied, but no change record was kept."""
    text = s(f"elsewhere_{status}", lang)
    return text + "\n" + s("no_record", lang) if no_record and status == "completed" else text


def expired_text(request: dict[str, Any], lang: str = "") -> str:
    """What the chat a card went to is told when nobody answered it in time."""
    return card_text(request, lang).split("\n", 1)[0] + "\n" + s("expired", lang)


#: Error codes an approved change can fail with that the person can do
#: something about, and what they are told. The desktop card says the same
#: (change-card.reason-* in the renderer's locales).
_FAILURE_CODES = {
    "zh-TW": {
        "PLUGIN_UPDATE_REQUIRED": "需要先更新 Navide 外掛「Plans」，到「Navide 外掛」頁更新後再試一次",
        "PLUGIN_TOOL_UNAVAILABLE": "Navide 外掛「Plans」已停用，到「Navide 外掛」頁啟用後再試一次",
    },
    "en": {
        "PLUGIN_UPDATE_REQUIRED": "the Navide plugin Plans needs an update. Update it on the Navide Plugins page, "
                                  "then try again",
        "PLUGIN_TOOL_UNAVAILABLE": "the Navide plugin Plans is turned off. Turn it on on the Navide Plugins page, "
                                   "then try again",
    },
}
#: The error codes :data:`_FAILURE_CODES` words.
FAILURE_CODES = frozenset(_FAILURE_CODES["en"])


def failure_text(error: Any, lang: str = "", error_code: Any = "") -> str:
    """What a chat is told when an approved change was not carried out: that
    it was not applied, with the reason when its error code is one the person
    can act on; never the error in its own words."""
    code = _lang(lang)
    if str(error or "") == REJECTED_ELSEWHERE:
        return decided_elsewhere_text("rejected", code)
    reason = _FAILURE_CODES[code].get(str(error_code or ""))
    return s("not_applied_why", code, reason=reason) if reason else s("not_applied", code)


def result_text(out: dict[str, Any], lang: str = "") -> str:
    """What a chat is told once a card's button was pressed and the change
    ran: done, or not applied."""
    code = _lang(lang)
    if out.get("error_code") == "apply-failed":
        # It crashed: not "cancelled", and not its error text.
        return failure_text(out.get("error"), code, out.get("reason_code"))
    if out.get("status") == "waiting":
        return s("still_working", code)
    if out.get("status") != "completed":
        return s("decided_no", code)
    results = [r for r in out.get("results") or [] if isinstance(r, dict)]
    failed = [r for r in results if not r.get("ok")]
    if failed:
        return failure_text(failed[0].get("error"), code, failed[0].get("error_code"))
    if out.get("kind") == "folder.start":
        return _FOLDER_START["folder.start"][code][5]
    return s("decided_ok", code)


# ── the other card languages (change_gate_locales/<code>.json) ─────────────
#
# One JSON object per language, keyed by table name. Each table takes the
# shape of its "en" side: a language-first table ({code: {key: text}}) gives
# {key: text}, a one-line table ({code: text}) the text, a kind-first table
# ({kind: {code: text}}) {kind: text}. A tuple is a JSON list. A dict key
# that is not a string is written as JSON-safe text: True/False/None as
# "true"/"false"/"null", a tuple as its parts joined by "=" (so
# ("guard.enabled", False) is "guard.enabled=false" and ("plan.pin", True)
# "plan.pin=true"). Two tables differ from the en side:
#   _ASKS     {kind: [one, counted]}, or [one, counted, sub] for a kind with a
#             sub-line (plan.pin and its kin): ``one`` names a single item,
#             ``counted`` holds {n} and is used for more than one or when a
#             title has several parts; either may hold {of}. In a locale of
#             PLURAL_FORMS ``counted`` is a list of that many forms, in CLDR
#             order (one, other; ru: one, few, many).
#   _ASK_WRAP {title, says, sep, last}: title (a question) and says (a statement) hold {subject} and {phrases}.
# _VERBS leaves out the kinds _AREA_VERBS words (it takes them from there)
# and _FIELDS leaves out hidden_args (worded through _GRAMMAR). The
# "settings_registry" section is read by settings_registry.py. Whatever a
# file lacks is English.

_LOCALE_DIR = Path(__file__).with_name("change_gate_locales")
_KIND_FIRST = ("_AREA_VERBS", "_NOTES", "_AREA_FAILED", "_SETTING_DONE", "_LEADS", "_BUILTIN_PLUGIN_NOTES",
               "_SETTING_NOTES", "_WARNINGS", "_CARD_WARNING", "_CARD_BUTTONS", "_FOLDER_START",
               "_FOLDER_KINDS")
_LANGUAGE_FIRST = (
    "_FAILURE_REASONS", "_VERBS", "_STRINGS", "_GRAMMAR", "_ASK_WRAP", "_SPEAKER_REFUSAL", "_CLI_FORCE_ON",
    "_CORRECTION", "_MOVES", "_GROUP_CHAT_BIND_NOTE", "_VERBS_WAY", "_NAMES", "_DETAIL", "_TELL_APART",
    "_NAMESPACE_LINE", "_BUILTIN_KEEPS_SECRETS", "_BIND_ON_APPROVE", "_RESTART_NOTE", "_NOT_SENT_YET", "_SETTING_ADDED",
    "_APPLICATION_FIELDS", "_APPLICATION_VALUES", "_APPLICATION_LINE", "_BY_AGENT", "_FIELDS", "_VALUES", "_CAPS",
    "_RISK", "_LOCAL_PATH", "_OTHER_CAPS", "_NEW_PERMISSIONS", "_GAVE_PERMISSIONS", "_UNTRUSTED_FOLDER", "_FOLDER",
    "_UNSIGNED", "_UNLISTED", "_REPLACES", "_REPLACED_SOURCE", "_REPLACES_STAGED", "_ADDED", "_ROLLBACK",
    "_SYNC_WHAT", "_SYNC_TEXT", "_HIDDEN", "_FAILURE_CODES", "_HIGH_RISK_NOTICE",
)
#: Keys of the en side a locale file leaves out.
_LEFT_OUT = {"_VERBS": frozenset(_AREA_VERBS), "_FIELDS": frozenset({"hidden_args"})}


def locale_key(key: Any) -> str:
    """A table key as a locale file writes it."""
    if isinstance(key, tuple):
        return "=".join(locale_key(part) for part in key)
    if key is True or key is False or key is None:
        return json.dumps(key)
    return str(key)


def _export(value: Any) -> Any:
    if isinstance(value, dict):
        return {locale_key(k): _export(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_export(v) for v in value]
    return value


def _merge(en: Any, given: Any) -> Any:
    """``en`` with what a locale file gives in its place, shape for shape;
    whatever is missing, empty or of another shape stays English."""
    if isinstance(en, dict):
        given = given if isinstance(given, dict) else {}
        return {k: _merge(v, given.get(locale_key(k))) for k, v in en.items()}
    if isinstance(en, tuple):
        ok = isinstance(given, list) and len(given) == len(en)
        return tuple(_merge(v, given[i] if ok else None) for i, v in enumerate(en))
    if isinstance(en, bool):
        return given if isinstance(given, bool) else en
    if isinstance(en, str):
        return given if isinstance(given, str) and (given or not en) else en
    return en


def _ask_reference(kind: str) -> tuple[str, ...]:
    """A kind's title phrases in English, as a locale file gives them."""
    verb, article, one, many, tail, sub = _ASKS[kind]["en"]
    single = " ".join(part for part in (verb, article, one.replace("{of}", "{of} ")) if part) + tail
    counted = f"{verb} {{n}} {many}{tail}" if _ASKS[kind]["zh-TW"][1] else single
    return (single, counted, sub) if sub else (single, counted)


def locale_reference(code: str = "") -> dict[str, Any]:
    """What a locale file holds, in English: the skeleton translators start
    from. For a locale of PLURAL_FORMS each counted title phrase is a list of
    its forms."""
    from . import settings_registry

    def ask(kind: str) -> list[Any]:
        entry: list[Any] = list(_ask_reference(kind))
        if code in PLURAL_FORMS:
            entry[1] = [entry[1]] * PLURAL_FORMS[code]
        return entry

    out: dict[str, Any] = {"_ASKS": {kind: ask(kind) for kind in _ASKS}}
    for name in _KIND_FIRST:
        out[name] = {locale_key(kind): _export(entry["en"]) for kind, entry in globals()[name].items()}
    for name in _LANGUAGE_FIRST:
        en = globals()[name]["en"]
        left_out = _LEFT_OUT.get(name, frozenset())
        out[name] = _export({k: v for k, v in en.items() if k not in left_out} if isinstance(en, dict) else en)
    out["settings_registry"] = settings_registry.locale_reference()
    return out


def _read_locale(code: str) -> dict[str, Any]:
    try:
        data = json.loads((_LOCALE_DIR / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


#: Each locale file as read, for settings_registry's section.
LOCALE_FILES: dict[str, dict[str, Any]] = {}


def _load_locales() -> None:
    for code in LOCALES:
        if code in ("zh-TW", "en"):
            continue
        data = LOCALE_FILES[code] = _read_locale(code)
        for name in _KIND_FIRST:
            given = data.get(name) if isinstance(data.get(name), dict) else {}
            for kind, entry in globals()[name].items():
                entry[code] = _merge(entry["en"], given.get(locale_key(kind)))
        asks = data.get("_ASKS") if isinstance(data.get("_ASKS"), dict) else {}
        for kind, entry in _ASKS.items():
            given = asks.get(kind)
            one, counted, *sub = _merge(_ask_reference(kind), given)
            forms = given[1] if isinstance(given, list) and len(given) > 1 else None
            if (code in PLURAL_FORMS and isinstance(forms, list) and len(forms) == PLURAL_FORMS[code]
                    and all(isinstance(form, str) and form for form in forms)):
                counted = tuple(forms)
            entry[code] = (one, counted, sub[0] if sub else "")
        for name in _LANGUAGE_FIRST:
            table = globals()[name]
            table[code] = _merge(table["en"], data.get(name))
        # Left out of the file: the en side's words, or _AREA_VERBS' own.
        _VERBS[code].update({k: v[code] for k, v in _AREA_VERBS.items()})


_load_locales()
RESEND_WORDS = frozenset(_STRINGS[code]["resend_word"].casefold() for code in LOCALES)
