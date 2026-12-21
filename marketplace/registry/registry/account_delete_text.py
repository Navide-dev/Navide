"""The account-deletion page's words, in each language it is offered in.

The language is picked on the server: ?lang= when it names one of LANGS, else
the browser's Accept-Language, else English. The errors are the only ones the
page shows: a server's own message never reaches the visitor.
"""

from __future__ import annotations

LANGS = ("en", "zh-TW", "ja")
LANG_NAMES = {"en": "English", "zh-TW": "繁體中文", "ja": "日本語"}

TEXT = {
    "en": {
        "title": "Delete your account — Navide Cloud",
        "heading": "Delete your Navide Cloud account",
        "warn": "Deleting your account cannot be undone.",
        "data_intro": "These are deleted for good:",
        "data_items": (
            "Your account, email and password",
            "The computers and phones linked to it, which are all signed out",
            "Your synced sessions and messages",
            "Files you stored in Navide Cloud and links you shared",
        ),
        "step1": "1. Get a code",
        "step2": "2. Confirm",
        "email": "Email",
        "password": "Password",
        "code": "6-digit code from the email",
        "noscript": "Turn on JavaScript in your browser to delete your account.",
        "send": "Send code",
        "delete": "Delete account",
        "sent": "A 6-digit code is on its way to your email. It works for 30 minutes.",
        "deleted": "Your account has been deleted.",
        "errors": {
            "invalid_code": "The code is wrong, already used or expired. Get a new code and try again.",
            "auth_rejected": "Email or password is wrong.",
            "too_many": "Too many tries. Try again later.",
            "unavailable": "Something went wrong. Try again later.",
        },
    },
    "zh-TW": {
        "title": "刪除帳號 — Navide Cloud",
        "heading": "刪除 Navide Cloud 帳號",
        "warn": "帳號刪除後無法復原。",
        "data_intro": "以下資料會永久刪除：",
        "data_items": (
            "帳號、email 與密碼",
            "連結的電腦和手機，全部都會登出",
            "同步的工作階段與訊息",
            "存在 Navide Cloud 的檔案和你分享的連結",
        ),
        "step1": "1. 取得驗證碼",
        "step2": "2. 確認刪除",
        "email": "Email",
        "password": "密碼",
        "code": "信中的 6 位數驗證碼",
        "noscript": "請在瀏覽器開啟 JavaScript 後再刪除帳號。",
        "send": "寄送驗證碼",
        "delete": "刪除帳號",
        "sent": "6 位數驗證碼已寄到你的信箱，30 分鐘內有效。",
        "deleted": "你的帳號已刪除。",
        "errors": {
            "invalid_code": "驗證碼錯誤、已使用或已過期。請重新取得驗證碼再試一次。",
            "auth_rejected": "Email 或密碼錯誤。",
            "too_many": "嘗試次數太多，請稍後再試。",
            "unavailable": "發生錯誤，請稍後再試。",
        },
    },
    "ja": {
        "title": "アカウントの削除 — Navide Cloud",
        "heading": "Navide Cloud アカウントの削除",
        "warn": "削除したアカウントは元に戻せません。",
        "data_intro": "次のデータは完全に削除されます：",
        "data_items": (
            "アカウント、メールアドレス、パスワード",
            "連携しているパソコンとスマートフォン（すべてサインアウトされます）",
            "同期したセッションとメッセージ",
            "Navide Cloud に保存したファイルと共有したリンク",
        ),
        "step1": "1. 確認コードを受け取る",
        "step2": "2. 削除を確定する",
        "email": "メールアドレス",
        "password": "パスワード",
        "code": "メールに記載された 6 桁のコード",
        "noscript": "アカウントを削除するには、ブラウザで JavaScript を有効にしてください。",
        "send": "コードを送信",
        "delete": "アカウントを削除",
        "sent": "6 桁のコードをメールで送信しました。有効期間は 30 分です。",
        "deleted": "アカウントを削除しました。",
        "errors": {
            "invalid_code": "コードが正しくないか、使用済みまたは期限切れです。新しいコードを受け取ってもう一度お試しください。",
            "auth_rejected": "メールアドレスまたはパスワードが正しくありません。",
            "too_many": "試行回数が多すぎます。しばらくしてからもう一度お試しください。",
            "unavailable": "エラーが発生しました。しばらくしてからもう一度お試しください。",
        },
    },
}


def pick(query_lang: str, accept_language: str) -> str:
    """?lang= when it names one of LANGS, else the browser's best match, else English."""
    if query_lang in LANGS:
        return query_lang
    ranked = []
    for index, part in enumerate(accept_language.split(",")):
        tag, _, params = part.strip().partition(";")
        params = params.strip()
        try:
            quality = float(params[2:]) if params.startswith("q=") else 1.0
        except ValueError:
            quality = 0.0
        if quality > 0:
            ranked.append((-quality, index, tag.strip().lower().split("-")[0]))
    for _, _, primary in sorted(ranked):
        if primary == "zh":
            return "zh-TW"
        if primary in ("ja", "en"):
            return primary
    return "en"
