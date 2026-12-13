"""The words of the notice buttons (notice_buttons) and of what pressing them answers,
in every Navide UI language."""

from __future__ import annotations

from typing import Any

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "expired": "⚠️ 這個按鈕已失效",
        "failed": "⚠️ 沒有成功，請稍後再按一次",
        "no_window": "⚠️ Navide 視窗沒有回應，請稍後再按一次",
    },
    "en-US": {
        "expired": "⚠️ This button has expired",
        "failed": "⚠️ That did not work; please press it again in a moment",
        "no_window": "⚠️ The Navide window is not answering; please press it again in a moment",
    },
    "ja-JP": {
        "expired": "⚠️ このボタンは期限切れです",
        "failed": "⚠️ うまくいきませんでした。少ししてからもう一度押してください",
        "no_window": "⚠️ Navide のウィンドウが応答しません。少ししてからもう一度押してください",
    },
    "zh-CN": {
        "expired": "⚠️ 这个按钮已失效",
        "failed": "⚠️ 没有成功，请稍后再按一次",
        "no_window": "⚠️ Navide 窗口没有响应，请稍后再按一次",
    },
    "ko-KR": {
        "expired": "⚠️ 이 버튼은 만료되었습니다",
        "failed": "⚠️ 실패했습니다. 잠시 후 다시 눌러 주세요",
        "no_window": "⚠️ Navide 창이 응답하지 않습니다. 잠시 후 다시 눌러 주세요",
    },
    "es-ES": {
        "expired": "⚠️ Este botón ha caducado",
        "failed": "⚠️ No ha funcionado; vuelve a pulsarlo dentro de un momento",
        "no_window": "⚠️ La ventana de Navide no responde; vuelve a pulsarlo dentro de un momento",
    },
    "fr-FR": {
        "expired": "⚠️ Ce bouton a expiré",
        "failed": "⚠️ Cela n’a pas fonctionné. Réessayez dans un instant",
        "no_window": "⚠️ La fenêtre Navide ne répond pas. Réessayez dans un instant",
    },
    "de-DE": {
        "expired": "⚠️ Diese Schaltfläche ist abgelaufen",
        "failed": "⚠️ Das hat nicht geklappt; bitte gleich noch einmal drücken",
        "no_window": "⚠️ Das Navide-Fenster antwortet nicht; bitte gleich noch einmal drücken",
    },
    "pt-BR": {
        "expired": "⚠️ Este botão expirou",
        "failed": "⚠️ Não funcionou; toque de novo daqui a pouco",
        "no_window": "⚠️ A janela do Navide não está respondendo; toque de novo daqui a pouco",
    },
    "ru-RU": {
        "expired": "⚠️ Срок действия этой кнопки истёк",
        "failed": "⚠️ Не получилось; нажмите ещё раз чуть позже",
        "no_window": "⚠️ Окно Navide не отвечает; нажмите ещё раз чуть позже",
    },
    "vi-VN": {
        "expired": "⚠️ Nút này đã hết hạn",
        "failed": "⚠️ Không thành công, vui lòng bấm lại sau ít phút",
        "no_window": "⚠️ Cửa sổ Navide không phản hồi, vui lòng bấm lại sau ít phút",
    },
}
DEFAULT_LANGUAGE = "zh-TW"


def text(lang: str, key: str, **kw: Any) -> str:
    return STRINGS.get(lang, STRINGS[DEFAULT_LANGUAGE])[key].format(**kw)
