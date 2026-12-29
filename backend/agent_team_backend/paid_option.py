"""Menu options and slash commands that buy credits, turn on extra usage, move
to a dearer plan or lift a spending limit. Nothing but the user at the computer
picks one, whether Navide Guard is on or off. It knows only these wordings, in
the languages Navide speaks.

In a Claude pane ``/fast`` and ``/code-review ultra`` (``/ultrareview``, its old
name) count too: they draw on extra usage once the user has turned it on for
the account.

Keep in sync with src/renderer/src/lib/paidOption.ts, pattern for pattern; both
are tested against backend/tests/data/paid_option_cases.json."""

from __future__ import annotations

import re

# A word boundary as the renderer's \b sees one: between ASCII letters and anything else.
_EDGE = r"(?:(?<=[A-Za-z0-9_])(?![A-Za-z0-9_])|(?<![A-Za-z0-9_])(?=[A-Za-z0-9_]))"
_GAP = r"(?:(?!\b(?:not|no|nicht|pas)\b)[^,.;:!?/·—–()，。；：！？、（）]){0,24}?"
_TIER = r"(?:pro|max|plus|ultra|team|business|enterprise|premium)"
_WHOSE = r"(?:to|your|my|our|the|an?|higher|bigger|current|chatgpt|claude|codex|cursor|copilot|gemini|google|ai|paid|pro|max|plus|ultra|team|business|\d+x)"
_EXTRA = r"(?:usage credits?|ai credits?|extra usage|on-demand (?:usage|spending|pricing)|usage-based (?:pricing|billing|usage)|pay[- ]as[- ]you[- ]go|overages?|auto[- ]?(?:reload|recharge|top[- ]?up))\b"


def _compile(*patterns: str) -> re.Pattern[str]:
    source = "|".join(patterns)
    for name, part in (("{GAP}", _GAP), ("{WHOSE}", _WHOSE), ("{EXTRA}", _EXTRA), ("{TIER}", _TIER)):
        source = source.replace(name, part)
    return re.compile(source.replace(r"\b", _EDGE), re.IGNORECASE)


_PAID_OPTION_RE = _compile(
    r"\b(?:switch(?:ing)? (?:over )?to|us(?:e|ing)|add(?:ing)?|buy(?:ing)?|purchas(?:e|ing)|get|request|allow|activate|enabl(?:e|ing)|turn(?:ing)? on|continue on|opt in to|pay for)(?=\s){GAP}\b{EXTRA}|\bwith {EXTRA}|\bturn {EXTRA} on\b",
    r"\b(?:buy|purchas)(?:e|ing)?(?=\s){GAP}\b(?:credits|tokens|plan|subscription|usage)\b|\b(?:get|add) (?:more|additional) usage\b",
    r"\b(?:add|get|use) (?:more )?credits(?=\s*$|\s*[(.,]| to (?:keep|continue)\b)|\badd(?:ing)? (?:more )?funds\b",
    r"\btop(?:ping)? up(?=\s*$|\s*[(.,]| (?:now|credits|balance|your|my|account)\b)|\bpay (?:now\b|[$€£¥])",
    r"^[^A-Za-z0-9]*(?:yes,? )?upgrade (?:plan|subscription)\b|\bupgrad(?:e|ing)(?: {WHOSE})+ (?:plan|subscription|account|tier)\b",
    r"\b(?:upgrad(?:e|ing)|subscribe) to (?:(?:the|an?|chatgpt|claude|codex|cursor|copilot|gemini|google|ai) )*(?:{TIER}|paid)\b(?![-.]\w)",
    r"\b(?:rais(?:e|ing)|increas(?:e|ing)|remov(?:e|ing)|lift|adjust|set|change)\b{GAP}\b(?:spend(?:ing)?|monthly|on-demand) (?:limit|cap|budget)\b",
    r"(?:購買|加購|儲值|加值|购买|加购|充值).{0,6}?(?:點數|点数|額度|额度|用量|方案|套餐|credits)",
    r"(?:開啟|啟用|改用|使用|切換到|切换到|换成|換成|开启|启用|打开|(?<![改使採采啟启禁停])用).{0,4}?(?:額外用量|額外額度|额外用量|额外额度|超額用量|超额用量|按量計費|按量计费|隨用隨付|随用随付|自動儲值|自动充值|usage credits|extra usage)",
    r"(?:升級|升级)(?:到|至|為|为|成)?\s*(?:你的|您的|更高的?|付費|付费|訂閱|订阅)*(?:方案|計畫|计划|套餐|訂閱|订阅|付費|付费|{TIER}\b)",
    r"(?:提高|調高|增加|取消|移除|解除|設定|調整|调高|设置|调整).{0,6}?(?:花費|消費|支出|花费|消费)上限",
    r"(?:クレジット|追加使用量|追加利用|従量課金)[をの]?(?:購入|追加|使用|利用|有効|オン|チャージ)|(?:支出|利用)上限を(?:引き上げ|解除|増や)",
    r"(?:プラン|サブスクリプション)を?アップグレード|(?:{TIER}|上位プラン|有料プラン)に(?:アップグレード|変更|切り替え)",
    r"(?:크레딧|추가 ?사용량?|종량제)(?:을|를|으로|로)?\s*(?:구매|구입|충전|추가|사용|활성화|켜|전환)|(?:지출|월) ?한도(?:를)?\s*(?:늘리|올리|높이|상향|해제)",
    r"(?:요금제|플랜|구독)(?:을|를)?\s*업그레이드|{TIER}(?:으로|로)\s*업그레이드",
    r"\b(?:comprar|compra|añadir|agregar|adicionar|activar|ativar|habilitar|usar|utilizar|obtener|obter|acheter|ajouter|activer|utiliser|obtenir)\b{GAP}(?:cr[eé]ditos?|cr[eé]dits?|uso (?:extra|adicional)|(?:utilisation|usage|consommation) (?:suppl[eé]mentaire|additionnel))",
    r"\b(?:mejorar|actualizar|ampliar|cambiar|atualizar|mudar|melhorar|fazer upgrade|mettre à niveau|améliorer|changer)\b{GAP}(?:plan\b(?! de)|plano\b(?! de)|suscripción|assinatura|forfait|abonnement)",
    r"\b(?:actualizar a|mejorar a|pasar a|mudar para|upgrade para|passer (?:à|au))\s(?:(?:un|le|el|o) )?(?:{TIER}\b|forfait)",
    r"\b(?:aumentar|subir|ampliar|quitar|remover|augmenter|relever|supprimer)\b{GAP}(?:límite|limite) (?:de gastos?|mensual|mensal|de dépenses|mensuelle)",
    r"\b(?:credits|guthaben|zusatznutzung|zusätzliche nutzung|extra-nutzung)\b{GAP}(?:kaufen|aufladen|aktivieren|einschalten|nutzen|verwenden|hinzufügen)",
    r"\b(?:tarif|plan|abo)\b{GAP}(?:upgraden|hochstufen)|\bauf (?:einen höheren tarif|{TIER})\s(?:upgraden|wechseln)|\b(?:ausgabenlimit|monatslimit)\b{GAP}(?:erhöhen|aufheben|entfernen|festlegen)",
    r"(?:купить|приобрести|добавить|использовать|включить|подключить){GAP}(?:кредит|дополнительн[а-яё]+ (?:использовани|лимит))|пополнить (?:баланс|сч[её]т)",
    r"(?:повысить|улучшить|обновить|сменить){GAP}(?:тариф|подписк)|перейти на (?:{TIER}\b|платн)|(?:увеличить|повысить|снять){GAP}(?:лимит расходов|месячный лимит)",
    r"\b(?:mua|thêm|bật|dùng|sử dụng|chuyển sang|nạp)\s{GAP}(?:tín dụng|credits|mức sử dụng bổ sung|sử dụng thêm)|(?:nâng cấp)\s{GAP}(?:gói|đăng ký|{TIER}\b)|(?:tăng|bỏ|gỡ)\s{GAP}(?:giới hạn|hạn mức) (?:chi tiêu|hàng tháng)",
)
# Right before those words: the row turns the spending down.
_DECLINED_RE = _compile(
    r"(?:\b(?:(?:do|will|would|can)(?:n['’]?t| not)|won['’]?t|not|never|no|without|stop|avoid|nicht|keine?n?|ohne|pas(?: de| d['’])?|sans|nunca|sin|sem)(?: want to| need to| have to)?|(?:^|[^а-яё])(?:не|без)|(?:không|đừng)(?: mua)?|não)\s+$",
    r"(?:(?<!要)不(?:要|用|想|會|会|需要)?|別|别|勿|無需|无需|停止|避免)(?:再|去)?\s*$",
)
# Right after them: the row turns it down, or names a page, a check or a file about it.
_NOT_SPENT_RE = _compile(
    r"^[にをでし]*(?:ない|ません|ず|せず)|^(?:하)?지\s?(?:않|말|마)",
    r"^[\s\"'-]*(?:pages?|buttons?|checks?|columns?|fields?|tables?|docs?|documents?|documentation|files?|tests?|scripts?|links?|apis?|endpoints?|components?|sections?|copy|labels?|modals?|dialogs?|flows?|logic|features?|handlers?|functions?|class|forms?|banners?|examples?|code|config|schema|screens?|tracking|metrics|stats|reports?|support|modules?)\b",
    r"^\s+(?:for|in|of|to|from) (?:the |an? |our |my )?(?:dev|server|config|code|repo|readme|tests?|schema|footer)\b",
    r"^\s*[的の]?(?:頁|页|按鈕|按钮|欄位|字段|文件|文檔|文档|功能|流程|測試|测试|元件|組件|组件|畫面|画面|文字|說明|说明|連結|链接|邏輯|逻辑|檢查|检查|程式|代码|表單|表单|ページ|ボタン|機能|テスト)",
)
# Before them in the same clause: work on such a feature, not a purchase.
_WORK_RE = _compile(
    r"(?:^|[,.;:!?/·—–()，。；：！？、（）])\s*(?:yes,? )?(?:(?:implement|write|fix|refactor|document|design|draft|rename)\b|新增|實作|實現|实现|撰寫|先寫|寫|写|修正|修復|修复|測試|测试|設計|设计|重構|重构)(?:(?!\b(?:and|then)\b|並|并|然後|然后|直接)[^,.;:!?/·—–()，。；：！？、（）])*$",
)
# A question that names the charge: agreeing to it spends the money.
_ASKED_RE = _compile(
    r"\b(?:extra usage|usage credits)(?=\s*(?:$|[,.;:!?/·—–()，。；：！？、（）]|(?:for|to|and|on|when|is|will|until|now|at)\b))|\b(?:be|get) (?:charged|billed)\b",
    r"額外用量|额外用量|額外收費|额外收费|(?:會|会)被?(?:扣款|收費|收费)",
)
# A row that turns it down; every other row under such a question agrees to it.
_REFUSES_RE = _compile(
    r"^[\s\[\]✔✓☐☑]*(?:no|n|not (?:now|yet|today)|never|(?:don['’]?t|do not) (?:turn (?:it )?on|enable|buy|use|upgrade|switch|add|purchase|continue|proceed)|cancel|reject|deny|decline|skip|abort|wait|later|maybe later|stop(?! asking)|keep waiting|keep (?:my|the) (?:current|plan|limit|free)|continue waiting|(?:use|try|switch to|continue (?:on|with)) (?:another|a different|a smaller) model(?=[\s.!]*$)|pause|go back|back|close|dismiss|exit|quit|cancelar|ahora no|agora não|esperar|non|annuler|plus tard|attendre|nein|abbrechen|später|warten|não|нет|отмена|не сейчас|позже|không|hủy|huỷ|để sau|いいえ|キャンセル|後で|아니요|아니오|취소|나중에|否|取消|拒絕|拒绝|稍後|稍后|返回|關閉|关闭|停止|停下|先停下|暫停|暂停|在這裡等|在这里等|先不要|暫不|暂不|不要|不用|不了|等待|等到)(?=$|[\s,.!)，。！）])",
    r"^[\s\[\]✔✓☐☑]*(?:不(?!再)|否|等到|等待|保持|維持|维持|待つ|待機)|^(?![\s\[\]✔✓☐☑]*(?:yes|ok(?:ay)?)\b).*\bwithout (?:extra usage|usage credits|buying|upgrading|paying)\b",
)
# … unless it goes on to agree ("No need to wait, continue").
_AGREES_RE = _compile(
    r"(?:^[\s\[\]✔✓☐☑]*|[,.;:()，。；：（）—–·!！?？]\s*|\s-\s+)(?:no |don['’]?t |do not |without |sin |sem |sans |pas de |kein(?:e|en)? |ohne |нет |без |não |không |不)(?:(?!rais|increas|chang|exceed|remov|lift|移除|取消|解除|aument|cambi|alter|повыш|увелич|tăng|vượt|提高|調高|调高|增加|更改|變更|变更|超過|超过|超出)[^,.;:()，。；：（）—–·!！?？])*(?:limit|límite|\bcaps?\b|\bmax(?:imum)?\b|budget|presupuesto|orçamento|лимит|огранич|бюджет|giới hạn|hạn mức|ngân sách|上限|限額|限额|預算|预算)(?![a-zа-я]*\s?(?:rais|increas|chang|exceed|remov|lift|移除|取消|解除|aument|cambi|alter|повыш|увелич|tăng|vượt|提高|調高|调高|增加|更改|變更|变更|超過|超过|超出))",
    r"\bno (?:need|problem|confirmation)\b|不限|\bunlimited\b|無上限|无上限|無限制|无限制|不(?:用|需|要|必)+(?:再)?(?:確認|确认|問|问|詢問|询问)|không cần xác nhận|não precisa|\bno hace falta|\b(?:skip|stop) (?:the )?wait|\b(?:don['’]?t|do not) (?:want to )?wait\b|不(?:用|必|要)?(?:再)?等|別等|别等|(?<!n't )(?<!n’t )(?<!not )(?:\b(?:continue|proceed|go ahead)\b(?! automatically)|\b(?:turn (?:it )?on|enable)\b)(?! (?:waiting|without|(?:on|with) (?:my|the|another|a different|a smaller)))|(?<!不)(?<!不要)(?<!不用)(?:(?<!自動)(?<!自动)(?:繼續|继续)|開啟|开启|啟用|启用)(?!等|用目前|使用目前)",
)
# An upgrade of nothing named: the plan's when a limit or another paid row is up, else software.
_BARE_RE = _compile(
    r"^[\s\[\]✔✓☐☑]*(?:yes,? )?(?:upgrade|subscribe|purchase|buy|(?:立即)?(?:升級|升级|訂閱|订阅|購買|购买))(?: now| today)?[\s.!！]*(?:\([^()]{1,12}\))?\s*$",
)
# A usage limit is what the menu is about.
_LIMIT_RE = _compile(
    r"\b(?:usage|rate|session|weekly|monthly|spend(?:ing)?|5-hour) limit\b|\bhit your\b|\bout of (?:credits|usage|quota)\b|\bquota\b|額度|额度|用量上限|利用上限|사용 한도",
)
_PAID_COMMAND_RE = re.compile(r"^\s*/(?:usage-credits|extra-usage|upgrade|rate-limit-options)(?=\s|$)", re.IGNORECASE)
_CLAUDE_EXTRA_COMMAND_RE = re.compile(r"^\s*/(?:fast(?!\s+off\b)|code-review\s+ultra|ultrareview)(?=\s|$)", re.IGNORECASE)


def _spends(words: re.Pattern[str], row: str, below: str = "") -> bool:
    """``words`` begin in ``row`` and are neither turned down nor work on such a feature."""
    text = f"{row} {below}"
    found = words.search(text)
    while found and found.start() < len(row):
        before = row[:found.start()]
        if not (_DECLINED_RE.search(before) or _WORK_RE.search(before) or _NOT_SPENT_RE.search(row[found.end():])):
            return True
        found = words.search(text, found.start() + 1)
    return False


def is_paid_option(option: str, below: str = "") -> bool:
    """True for a menu row that spends, or commits to spending, the user's money.
    ``below``: the screen line under it, where a narrow pane wraps the row; it
    counts only for words that begin in the row itself."""
    return _spends(_PAID_OPTION_RE, option or "", below)


def paid_menu_rows(question: str, rows: list[tuple[str, str]]) -> list[int]:
    """The rows (1-based) of a menu that spend the user's money, each given with
    the line below it. ``question``: the few lines right above the first row,
    read for a row that names nothing itself ("Yes", "Upgrade now"). When it is
    the question that names the charge, every row but a refusal is one."""
    paid = [is_paid_option(option, below) for option, below in rows]
    asks = any(_spends(words, text) for words in (_PAID_OPTION_RE, _ASKED_RE)
               for text in (question.replace("\n", " "), *question.split("\n")))
    limited = any(paid) or bool(_LIMIT_RE.search(question))
    return [n for n, (option, _) in enumerate(rows, 1)
            if paid[n - 1] or (limited and _BARE_RE.search(option))
            or (asks and (not _REFUSES_RE.search(option) or bool(_AGREES_RE.search(option))))]


def is_paid_command(text: str, agent: str = "") -> bool:
    """True for text a CLI would take as one of its paid slash commands; ``agent``
    is the CLI, for the ones only Claude has."""
    return bool(_PAID_COMMAND_RE.match(text or "")
                or (agent == "claude" and _CLAUDE_EXTRA_COMMAND_RE.match(text or "")))
