"""/sync in the user's direct chat: the synced items waiting for their yes, in one message.

Another device of the account can sync in a skill, an MCP server or a prompt
that would change what runs here; ``sync_approvals`` holds each until the user
decides. Nothing pushes them to a chat (user decision 2026-12-16): /sync lists
them, as Settings > Sync does when it is opened.

One message, edited in place:

- the list: a line per item (the device it came from, what it is, its name), a
  button per item, then "Apply all" and "Skip all";
- an item: every field that decides what runs here (env and header names only),
  as the confirmation card showed it, with "Apply", "Skip" and "Back to list";
  a long text shows its first lines and follows as a file;
- "Apply all" asks once more, naming how many and each one.

A decided item leaves the list; an empty list says so. A Telegram client can
send any callback data, so a button carries a random token and nothing else:
the token names the menu, the action and, for an item, the version (digest) it
was shown at. A press counts only from the menu's owner in its own chat, and a
version that changed since is refused and the list shown again. Every render
mints fresh tokens and kills the last ones.
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import quick_menu

CALLBACK_PREFIX = "nv8:"
WORDS = {"/sync"}
TOKEN_ALPHABET = quick_menu.TOKEN_ALPHABET
TOKEN_LENGTH = 10
MENU_TTL_S = 1800.0
MAX_MENUS = 50
LABEL_MAX = 30
_CALLBACK_RE = re.compile(rf"^nv8:([{TOKEN_ALPHABET}]{{{TOKEN_LENGTH}}})$")

#: An item as the menu knows it: (scope, item_id, digest).
Key = tuple[str, str, str]

STRINGS: dict[str, dict[str, str]] = {
    "zh-TW": {
        "title": "🔄 其他裝置同步過來、等你確認的項目（{n}）",
        "none": "✅ 沒有待確認的同步項目",
        "from_unknown": "另一台裝置",
        "mcp": "MCP", "skill": "技能", "prompt": "提示詞",
        "go": "✅ 執行", "no": "🚫 不要", "back": "↩️ 返回清單",
        "all_go": "✅ 全部執行", "all_no": "🚫 全部不要",
        "confirm_all": "⚠️ 要執行全部 {n} 項嗎？執行後會改變這台電腦上跑的東西：",
        "confirm_go": "✅ 確定全部執行",
        "applied": "✅ 已執行：{name}", "rejected": "🚫 已不要：{name}",
        "deferred": "✅ 已執行：{name}（檔案下載完成後套用）",
        "stale": "🔄 有項目更新了，清單已重新整理",
        "offline": "⚠️ {name}：這台電腦沒有連上 Navide Cloud，還在等確認",
        "local_changed": "⚠️ {name}：這台的版本後來改過了，這一項已經不適用",
        "cannot_show": "⚠️ {name}：內容無法完整顯示，沒有執行，可以選「不要」",
        "not_written": "⚠️ {name}：沒能寫入這台電腦，還在等確認",
        "expired": "這份清單已經過期，請再傳一次 /sync",
        "not_owner": "這份清單是別人開的，請自己傳一次 /sync",
    },
    "en-US": {
        "title": "🔄 Items synced from your other devices, waiting for you ({n})",
        "none": "✅ No synced items are waiting",
        "from_unknown": "Another device",
        "mcp": "MCP", "skill": "Skill", "prompt": "Prompt",
        "go": "✅ Apply", "no": "🚫 Skip", "back": "↩️ Back to list",
        "all_go": "✅ Apply all", "all_no": "🚫 Skip all",
        "confirm_all": "⚠️ Apply all {n}? They change what runs on this computer:",
        "confirm_go": "✅ Yes, apply all",
        "applied": "✅ Applied: {name}", "rejected": "🚫 Skipped: {name}",
        "deferred": "✅ Applied: {name} (once its files finish downloading)",
        "stale": "🔄 Something changed; the list is up to date again",
        "offline": "⚠️ {name}: this computer is not connected to Navide Cloud; still waiting",
        "local_changed": "⚠️ {name}: the copy on this computer changed since; this no longer applies",
        "cannot_show": "⚠️ {name}: it can't be shown in full, so it was not applied; you can skip it",
        "not_written": "⚠️ {name}: this computer could not write it; still waiting",
        "expired": "This list has expired. Send /sync again",
        "not_owner": "Someone else opened this list. Send /sync yourself",
    },
    "ja-JP": {
        "title": "🔄 ほかのデバイスから同期され、確認を待っている項目（{n}）",
        "none": "✅ 確認待ちの同期項目はありません",
        "from_unknown": "別のデバイス",
        "mcp": "MCP", "skill": "スキル", "prompt": "プロンプト",
        "go": "✅ 適用", "no": "🚫 適用しない", "back": "↩️ 一覧に戻る",
        "all_go": "✅ すべて適用", "all_no": "🚫 すべて適用しない",
        "confirm_all": "⚠️ {n} 件すべてを適用しますか？このコンピューターで動くものが変わります：",
        "confirm_go": "✅ すべて適用する",
        "applied": "✅ 適用しました：{name}", "rejected": "🚫 適用しませんでした：{name}",
        "deferred": "✅ 適用しました：{name}（ファイルのダウンロード後に反映）",
        "stale": "🔄 項目が更新されたため、一覧を更新しました",
        "offline": "⚠️ {name}：このコンピューターは Navide Cloud に接続していません。確認待ちのままです",
        "local_changed": "⚠️ {name}：このコンピューターの版がその後変わったため、適用できません",
        "cannot_show": "⚠️ {name}：内容をすべて表示できないため適用していません。「適用しない」を選べます",
        "not_written": "⚠️ {name}：このコンピューターに書き込めませんでした。確認待ちのままです",
        "expired": "この一覧は期限切れです。もう一度 /sync を送ってください",
        "not_owner": "この一覧はほかの人が開いたものです。ご自身で /sync を送ってください",
    },
    "zh-CN": {
        "title": "🔄 其他设备同步过来、等你确认的项目（{n}）",
        "none": "✅ 没有待确认的同步项目",
        "from_unknown": "另一台设备",
        "mcp": "MCP", "skill": "技能", "prompt": "提示词",
        "go": "✅ 执行", "no": "🚫 不要", "back": "↩️ 返回列表",
        "all_go": "✅ 全部执行", "all_no": "🚫 全部不要",
        "confirm_all": "⚠️ 要执行全部 {n} 项吗？执行后会改变这台电脑上运行的东西：",
        "confirm_go": "✅ 确定全部执行",
        "applied": "✅ 已执行：{name}", "rejected": "🚫 已不要：{name}",
        "deferred": "✅ 已执行：{name}（文件下载完成后应用）",
        "stale": "🔄 有项目更新了，列表已重新整理",
        "offline": "⚠️ {name}：这台电脑没有连上 Navide Cloud，还在等确认",
        "local_changed": "⚠️ {name}：这台的版本后来改过了，这一项已经不适用",
        "cannot_show": "⚠️ {name}：内容无法完整显示，没有执行，可以选“不要”",
        "not_written": "⚠️ {name}：没能写入这台电脑，还在等确认",
        "expired": "这份列表已经过期，请再发一次 /sync",
        "not_owner": "这份列表是别人打开的，请自己发一次 /sync",
    },
    "ko-KR": {
        "title": "🔄 다른 기기에서 동기화되어 확인을 기다리는 항목 ({n})",
        "none": "✅ 확인을 기다리는 동기화 항목이 없습니다",
        "from_unknown": "다른 기기",
        "mcp": "MCP", "skill": "스킬", "prompt": "프롬프트",
        "go": "✅ 적용", "no": "🚫 적용 안 함", "back": "↩️ 목록으로",
        "all_go": "✅ 모두 적용", "all_no": "🚫 모두 적용 안 함",
        "confirm_all": "⚠️ {n}개를 모두 적용할까요? 이 컴퓨터에서 실행되는 것이 바뀝니다:",
        "confirm_go": "✅ 모두 적용하기",
        "applied": "✅ 적용함: {name}", "rejected": "🚫 적용 안 함: {name}",
        "deferred": "✅ 적용함: {name} (파일 다운로드가 끝나면 반영)",
        "stale": "🔄 항목이 바뀌어 목록을 새로 고쳤습니다",
        "offline": "⚠️ {name}: 이 컴퓨터가 Navide Cloud에 연결되어 있지 않아 아직 확인을 기다립니다",
        "local_changed": "⚠️ {name}: 이 컴퓨터의 버전이 그 뒤로 바뀌어 더는 적용되지 않습니다",
        "cannot_show": "⚠️ {name}: 내용을 모두 표시할 수 없어 적용하지 않았습니다. '적용 안 함'을 고를 수 있습니다",
        "not_written": "⚠️ {name}: 이 컴퓨터에 쓰지 못해 아직 확인을 기다립니다",
        "expired": "이 목록은 만료되었습니다. /sync를 다시 보내세요",
        "not_owner": "다른 사람이 연 목록입니다. 직접 /sync를 보내세요",
    },
    "es-ES": {
        "title": "🔄 Elementos sincronizados desde tus otros dispositivos que esperan tu confirmación ({n})",
        "none": "✅ No hay elementos sincronizados pendientes",
        "from_unknown": "Otro dispositivo",
        "mcp": "MCP", "skill": "Habilidad", "prompt": "Prompt",
        "go": "✅ Aplicar", "no": "🚫 Omitir", "back": "↩️ Volver a la lista",
        "all_go": "✅ Aplicar todo", "all_no": "🚫 Omitir todo",
        "confirm_all": "⚠️ ¿Aplicar los {n}? Cambian lo que se ejecuta en este equipo:",
        "confirm_go": "✅ Sí, aplicar todo",
        "applied": "✅ Aplicado: {name}", "rejected": "🚫 Omitido: {name}",
        "deferred": "✅ Aplicado: {name} (cuando terminen de descargarse sus archivos)",
        "stale": "🔄 Algo cambió; la lista está actualizada de nuevo",
        "offline": "⚠️ {name}: este equipo no está conectado a Navide Cloud; sigue pendiente",
        "local_changed": "⚠️ {name}: la copia de este equipo cambió desde entonces; ya no aplica",
        "cannot_show": "⚠️ {name}: no se puede mostrar completo, así que no se aplicó; puedes omitirlo",
        "not_written": "⚠️ {name}: este equipo no pudo escribirlo; sigue pendiente",
        "expired": "Esta lista caducó. Envía /sync de nuevo",
        "not_owner": "Otra persona abrió esta lista. Envía /sync tú mismo",
    },
    "fr-FR": {
        "title": "🔄 Éléments synchronisés depuis vos autres appareils, en attente de votre accord ({n})",
        "none": "✅ Aucun élément synchronisé en attente",
        "from_unknown": "Un autre appareil",
        "mcp": "MCP", "skill": "Compétence", "prompt": "Prompt",
        "go": "✅ Appliquer", "no": "🚫 Ignorer", "back": "↩️ Retour à la liste",
        "all_go": "✅ Tout appliquer", "all_no": "🚫 Tout ignorer",
        "confirm_all": "⚠️ Appliquer les {n} ? Ils changent ce qui s’exécute sur cet ordinateur :",
        "confirm_go": "✅ Oui, tout appliquer",
        "applied": "✅ Appliqué : {name}", "rejected": "🚫 Ignoré : {name}",
        "deferred": "✅ Appliqué : {name} (une fois ses fichiers téléchargés)",
        "stale": "🔄 Un élément a changé ; la liste est à jour",
        "offline": "⚠️ {name} : cet ordinateur n’est pas connecté à Navide Cloud ; toujours en attente",
        "local_changed": "⚠️ {name} : la copie de cet ordinateur a changé depuis ; cela ne s’applique plus",
        "cannot_show": "⚠️ {name} : impossible de l’afficher en entier, il n’a donc pas été appliqué ; vous pouvez l’ignorer",
        "not_written": "⚠️ {name} : cet ordinateur n’a pas pu l’écrire ; toujours en attente",
        "expired": "Cette liste a expiré. Envoyez /sync à nouveau",
        "not_owner": "Quelqu’un d’autre a ouvert cette liste. Envoyez /sync vous-même",
    },
    "de-DE": {
        "title": "🔄 Von deinen anderen Geräten synchronisiert, wartet auf deine Bestätigung ({n})",
        "none": "✅ Keine synchronisierten Elemente warten",
        "from_unknown": "Ein anderes Gerät",
        "mcp": "MCP", "skill": "Skill", "prompt": "Prompt",
        "go": "✅ Übernehmen", "no": "🚫 Nicht übernehmen", "back": "↩️ Zurück zur Liste",
        "all_go": "✅ Alle übernehmen", "all_no": "🚫 Keine übernehmen",
        "confirm_all": "⚠️ Alle {n} übernehmen? Sie ändern, was auf diesem Computer läuft:",
        "confirm_go": "✅ Ja, alle übernehmen",
        "applied": "✅ Übernommen: {name}", "rejected": "🚫 Nicht übernommen: {name}",
        "deferred": "✅ Übernommen: {name} (sobald seine Dateien heruntergeladen sind)",
        "stale": "🔄 Etwas hat sich geändert; die Liste ist wieder aktuell",
        "offline": "⚠️ {name}: Dieser Computer ist nicht mit Navide Cloud verbunden; wartet weiter",
        "local_changed": "⚠️ {name}: Die Kopie auf diesem Computer hat sich seitdem geändert; das gilt nicht mehr",
        "cannot_show": "⚠️ {name}: Kann nicht vollständig angezeigt werden und wurde nicht übernommen; du kannst es ablehnen",
        "not_written": "⚠️ {name}: Dieser Computer konnte es nicht schreiben; wartet weiter",
        "expired": "Diese Liste ist abgelaufen. Sende /sync erneut",
        "not_owner": "Jemand anderes hat diese Liste geöffnet. Sende selbst /sync",
    },
    "pt-BR": {
        "title": "🔄 Itens sincronizados dos seus outros dispositivos aguardando sua confirmação ({n})",
        "none": "✅ Nenhum item sincronizado aguardando",
        "from_unknown": "Outro dispositivo",
        "mcp": "MCP", "skill": "Habilidade", "prompt": "Prompt",
        "go": "✅ Aplicar", "no": "🚫 Ignorar", "back": "↩️ Voltar à lista",
        "all_go": "✅ Aplicar tudo", "all_no": "🚫 Ignorar tudo",
        "confirm_all": "⚠️ Aplicar todos os {n}? Eles mudam o que roda neste computador:",
        "confirm_go": "✅ Sim, aplicar tudo",
        "applied": "✅ Aplicado: {name}", "rejected": "🚫 Ignorado: {name}",
        "deferred": "✅ Aplicado: {name} (quando os arquivos terminarem de baixar)",
        "stale": "🔄 Algo mudou; a lista foi atualizada",
        "offline": "⚠️ {name}: este computador não está conectado ao Navide Cloud; ainda aguardando",
        "local_changed": "⚠️ {name}: a cópia deste computador mudou desde então; isto não se aplica mais",
        "cannot_show": "⚠️ {name}: não pode ser mostrado por inteiro, então não foi aplicado; você pode ignorá-lo",
        "not_written": "⚠️ {name}: este computador não conseguiu gravá-lo; ainda aguardando",
        "expired": "Esta lista expirou. Envie /sync de novo",
        "not_owner": "Outra pessoa abriu esta lista. Envie /sync você mesmo",
    },
    "ru-RU": {
        "title": "🔄 Синхронизировано с других ваших устройств и ждёт подтверждения ({n})",
        "none": "✅ Синхронизированных элементов, ждущих подтверждения, нет",
        "from_unknown": "Другое устройство",
        "mcp": "MCP", "skill": "Навык", "prompt": "Промпт",
        "go": "✅ Применить", "no": "🚫 Не применять", "back": "↩️ К списку",
        "all_go": "✅ Применить все", "all_no": "🚫 Не применять ни одного",
        "confirm_all": "⚠️ Применить все {n}? Они изменят то, что работает на этом компьютере:",
        "confirm_go": "✅ Да, применить все",
        "applied": "✅ Применено: {name}", "rejected": "🚫 Не применено: {name}",
        "deferred": "✅ Применено: {name} (после загрузки его файлов)",
        "stale": "🔄 Что-то изменилось; список обновлён",
        "offline": "⚠️ {name}: этот компьютер не подключён к Navide Cloud; ждёт подтверждения",
        "local_changed": "⚠️ {name}: копия на этом компьютере с тех пор изменилась; это больше не применимо",
        "cannot_show": "⚠️ {name}: нельзя показать полностью, поэтому не применено; можно не применять",
        "not_written": "⚠️ {name}: этот компьютер не смог записать; ждёт подтверждения",
        "expired": "Этот список устарел. Отправьте /sync ещё раз",
        "not_owner": "Этот список открыл другой человек. Отправьте /sync сами",
    },
    "vi-VN": {
        "title": "🔄 Mục đồng bộ từ thiết bị khác của bạn, đang chờ bạn xác nhận ({n})",
        "none": "✅ Không có mục đồng bộ nào đang chờ",
        "from_unknown": "Một thiết bị khác",
        "mcp": "MCP", "skill": "Kỹ năng", "prompt": "Prompt",
        "go": "✅ Áp dụng", "no": "🚫 Bỏ qua", "back": "↩️ Về danh sách",
        "all_go": "✅ Áp dụng tất cả", "all_no": "🚫 Bỏ qua tất cả",
        "confirm_all": "⚠️ Áp dụng cả {n} mục? Chúng thay đổi những gì chạy trên máy tính này:",
        "confirm_go": "✅ Có, áp dụng tất cả",
        "applied": "✅ Đã áp dụng: {name}", "rejected": "🚫 Đã bỏ qua: {name}",
        "deferred": "✅ Đã áp dụng: {name} (khi tệp tải xong)",
        "stale": "🔄 Có mục thay đổi; danh sách đã được cập nhật",
        "offline": "⚠️ {name}: máy tính này chưa kết nối Navide Cloud; vẫn đang chờ",
        "local_changed": "⚠️ {name}: bản trên máy tính này đã thay đổi sau đó; mục này không còn áp dụng",
        "cannot_show": "⚠️ {name}: không thể hiển thị đầy đủ nên chưa áp dụng; bạn có thể bỏ qua",
        "not_written": "⚠️ {name}: máy tính này không ghi được; vẫn đang chờ",
        "expired": "Danh sách này đã hết hạn. Hãy gửi lại /sync",
        "not_owner": "Người khác đã mở danh sách này. Hãy tự gửi /sync",
    },
}
DEFAULT_LANGUAGE = "zh-TW"
_WHAT = {"mcp": "mcp", "skills": "skill", "skill-files": "skill", "prompts": "prompt"}


def text(lang: str, key: str, **kw: Any) -> str:
    from ..change_gate_text import clean

    values = {k: clean(v, None) if isinstance(v, str) else v for k, v in kw.items()}
    return STRINGS.get(lang, STRINGS[DEFAULT_LANGUAGE])[key].format(**values)


def what(lang: str, scope: str) -> str:
    return text(lang, _WHAT.get(scope, "mcp"))


def parse_callback(data: str) -> str | None:
    m = _CALLBACK_RE.match(data or "")
    return m.group(1) if m else None


def is_command(body: str, identity: str = "") -> bool:
    """``/sync``, optionally ``@bot``-addressed or after a mention (as /pending)."""
    from .relay import is_command_word

    return is_command_word(body, "/sync", identity)


@dataclass
class Item:
    key: Key
    device: str
    name: str

    @property
    def scope(self) -> str:
        return self.key[0]


@dataclass
class Menu:
    id: str
    location_key: str
    sender_id: str
    lang: str
    chat_ref: dict[str, Any]
    created: float
    step: str = "list"  # list | item | confirm_all
    items: list[Item] = field(default_factory=list)
    item: Key | None = None
    #: Lines above the list: how the last press went.
    notes: list[str] = field(default_factory=list)
    message_id: str = ""
    tokens: list[str] = field(default_factory=list)
    #: The item versions whose whole text was already sent as a file.
    attached: set[Key] = field(default_factory=set)
    #: A press is being handled: it renders the menu itself when done.
    busy: bool = False

    def find(self, key: Key | None) -> Item | None:
        return next((i for i in self.items if i.key == key), None)


@dataclass
class Press:
    menu: Menu
    action: str  # open | go | no | back | all_ask | all_go | all_no
    keys: tuple[Key, ...] = ()


def _label(s: str) -> str:
    return s if len(s) <= LABEL_MAX else s[: LABEL_MAX - 1] + "…"


class SyncMenus:
    """The open /sync menus and the tokens of their live buttons."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._menus: dict[str, Menu] = {}
        self._tokens: dict[str, tuple[str, str, tuple[Key, ...]]] = {}

    def open_menus(self) -> list[Menu]:
        self._prune()
        return list(self._menus.values())

    def create(self, *, location_key: str, sender_id: str, lang: str, chat_ref: dict[str, Any],
               items: list[Item]) -> Menu:
        self._prune()
        while len(self._menus) >= MAX_MENUS:
            self.close(next(iter(self._menus.values())))
        menu = Menu(id=secrets.token_hex(6), location_key=location_key, sender_id=sender_id, lang=lang,
                    chat_ref=dict(chat_ref), created=self._clock(), items=items)
        self._menus[menu.id] = menu
        return menu

    def press(self, token: str, location_key: str, sender_id: str) -> tuple[Press | None, str]:
        self._prune()
        hit = self._tokens.get(token)
        menu = self._menus.get(hit[0]) if hit else None
        if hit is None or menu is None or menu.location_key != location_key:
            return None, "expired"
        if menu.sender_id != sender_id:
            return None, "not_owner"
        return Press(menu, hit[1], hit[2]), ""

    def freeze(self, menu: Menu) -> None:
        for t in menu.tokens:
            self._tokens.pop(t, None)
        menu.tokens = []

    def close(self, menu: Menu) -> None:
        self.freeze(menu)
        self._menus.pop(menu.id, None)

    def render(self, menu: Menu, detail: str = "") -> tuple[str, list[list[tuple[str, str]]]]:
        """The message and its button rows for the menu's step, on fresh tokens.
        ``detail`` is the open item's text (the item step)."""
        self.freeze(menu)
        lang = menu.lang

        def button(label: str, action: str, *keys: Key) -> tuple[str, str]:
            token = "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(TOKEN_LENGTH))
            self._tokens[token] = (menu.id, action, tuple(keys))
            menu.tokens.append(token)
            return _label(label), f"{CALLBACK_PREFIX}{token}"

        item = menu.find(menu.item)
        if menu.step == "item" and item is not None:
            return detail, [[button(text(lang, "go"), "go", item.key), button(text(lang, "no"), "no", item.key)],
                            [button(text(lang, "back"), "back")]]
        notes = list(menu.notes)
        if not menu.items:
            return "\n".join([*notes, text(lang, "none")]), []
        lines = [f"{n}. {self.line(lang, i)}" for n, i in enumerate(menu.items, 1)]
        keys = [i.key for i in menu.items]
        if menu.step == "confirm_all":
            body = "\n".join([text(lang, "confirm_all", n=len(lines)), *lines])
            return body, [[button(text(lang, "confirm_go"), "all_go", *keys)], [button(text(lang, "back"), "back")]]
        menu.step = "list"
        body = "\n".join([*notes, text(lang, "title", n=len(lines)), *lines])
        rows = [[button(f"{n}. {i.name}", "open", i.key)] for n, i in enumerate(menu.items, 1)]
        rows.append([button(text(lang, "all_go"), "all_ask"), button(text(lang, "all_no"), "all_no", *keys)])
        return body, rows

    @staticmethod
    def line(lang: str, item: Item) -> str:
        return f"{item.device or text(lang, 'from_unknown')} · {what(lang, item.scope)} · {item.name}"

    def _prune(self) -> None:
        cutoff = self._clock() - MENU_TTL_S
        for menu in [m for m in self._menus.values() if m.created < cutoff]:
            self.close(menu)
