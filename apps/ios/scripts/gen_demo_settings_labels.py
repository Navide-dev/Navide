"""Generate apps/ios/Navide/Resources/demoSettingsLabels.json.

The demo computer's settings catalog (demoSettings.json, byte-identical to
Android's demo-settings-catalog.json) is English. A real computer words every
label in the phone's language (mobile_settings.build_catalog(lang)); this
overlay lets the demo do the same.

Shape: {"<lang>": {"<key>": "<label>"}} for every non-English language of
mobile_settings_labels.json. Keys name a string by the catalog's ids (see
``demo_strings``); only strings whose translation differs from the English are
written. Sources, in order:

  a. the backend item with the same id (section, group, item, field, option,
     row action): the label key build_catalog words it with;
  b. the same English text in mobile_settings_labels.json en-US;
  c. zh-TW only: Android's demo-settings-zh-TW.json (written for these strings);
  d. the same English text anywhere in the window's locale files (then
     ignoring case: "Navide Plugins"), then an en-US template there with
     numeric placeholders ("{count} rules");
  e. demo_settings_manual.json ({"<lang>": {"<English>": "<label>"}}),
     hand-written for strings no source above has; --report marks them
     "manual".

Rows' own labels and values and share choices are the demo's data and stay as
they are, like on a real computer.

Run from the repo root, isolated from the real home:

  HOME="$(mktemp -d)" uv --project backend run python apps/ios/scripts/gen_demo_settings_labels.py

``--check`` exits 1 when the file is out of date; ``--report`` prints what
stayed English per language.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

from agent_team_backend import mobile_settings as ms
from agent_team_backend import mobile_settings_lists as msl

ROOT = Path(__file__).resolve().parents[3]
DEMO = ROOT / "apps/ios/Navide/Resources/demoSettings.json"
OUT = ROOT / "apps/ios/Navide/Resources/demoSettingsLabels.json"
ANDROID_ZH = ROOT / "apps/android/app/src/main/assets/demo-settings-zh-TW.json"
MANUAL = Path(__file__).resolve().with_name("demo_settings_manual.json")
EN = ms.FALLBACK_LANGUAGE
#: Names and demo data no computer translates.
KEEP = {"Navide Cloud", "Telegram", "Claude", "Codex", "Claude Code", "Gemini CLI"}
VERSION = re.compile(r"^\d+(\.\d+)+$")

LABELS = json.loads(ms.LABELS_PATH.read_text("utf-8"))
LANGS = [lang for lang in sorted(LABELS) if lang != EN]


def _flat(node, prefix=""):
    if isinstance(node, str):
        yield prefix, node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _flat(v, f"{prefix}.{k}" if prefix else k)


#: The window's whole locale files, flattened: lang -> key -> text.
LOCALES = {p.stem: dict(_flat(json.loads(p.read_text("utf-8")))) for p in sorted(ms.LOCALES_DIR.glob("*.json"))}


def word(key: str, lang: str, **params) -> str:
    """The window's text for key in lang, without the desktop-language fallback."""
    if msl.has_own_text(key):
        found = msl._TEXT[key].get(lang) or msl._TEXT[key][EN]  # noqa: SLF001
    else:
        found = LABELS.get(lang, {}).get(key) or ""
    if not found:
        return ""
    found = ms._plural(found, params.get("count", params.get("n")))  # noqa: SLF001
    return re.sub(r"\{(\w+)\}", lambda m: str(params.get(m.group(1), m.group(0))), found)


# ── what the backend words each id with ──────────────────────────────────

def backend_keys() -> dict[str, tuple[str, dict]]:
    """Stable key (as demo_strings names it) -> (label key, params)."""
    keys: dict[str, tuple[str, dict]] = {}
    for section in ms.CATALOG:
        keys[f"s:{section.id}"] = (section.label, {})
        for group in section.groups:
            keys[f"g:{section.id}/{group.id}"] = (group.label, {})
    for item in ms._all_items():  # noqa: SLF001
        if isinstance(item, ms.Setting):
            iid = item.key
            keys[f"i:{iid}"] = (ms._label_key(item), {})  # noqa: SLF001
            if ms._help_key(item):  # noqa: SLF001
                keys[f"i:{iid}#help"] = (ms._help_key(item), {})  # noqa: SLF001
            for value, key, params in item.options:
                keys[f"o:{iid}/{value}"] = (key, params)
            continue
        iid = item.id
        keys[f"i:{iid}"] = (item.label, {})
        if isinstance(item, ms.Action) and item.confirm:
            keys[f"i:{iid}#confirmText"] = (item.confirm, {})
        if isinstance(item, ms.ListItem):
            if item.help:
                keys[f"i:{iid}#help"] = (item.help, {})
            for f in item.fields:
                keys[f"f:{iid}/{f.id}"] = (f.label, f.params)
                if not callable(f.options):
                    for option in f.options:
                        keys[f"o:{iid}/{f.id}/{option[0]}"] = (option[1], option[2])
    for action in msl.row_actions():
        keys[f"a:{action.id}"] = (action.label, {})
        if action.confirm:
            keys[f"a:{action.id}#confirmText"] = (action.confirm, {})
    return keys


# ── the demo's strings, each with its stable key ─────────────────────────

def demo_strings(catalog: dict) -> list[tuple[str, str]]:
    """(key, English) for every string the computer words. The iOS walker
    (MockTransport.worded) builds the same keys."""
    out: list[tuple[str, str]] = []
    for s in catalog["sections"]:
        out.append((f"s:{s['id']}", s["label"]))
        for g in s["groups"]:
            out.append((f"g:{s['id']}/{g['id']}", g["label"]))
            for i in g["items"]:
                iid = i["id"]
                out.append((f"i:{iid}", i["label"]))
                for k in ("help", "confirmText"):
                    if k in i:
                        out.append((f"i:{iid}#{k}", i[k]))
                if i["type"] == "state" and isinstance(i.get("value"), str):
                    out.append((f"i:{iid}#value", i["value"]))
                for o in i.get("options", []) + i.get("words", []):
                    out.append((f"o:{iid}/{o['value']}", o["label"]))
                for f in i.get("fields", []):
                    out.append((f"f:{iid}/{f['id']}", f["label"]))
                    for o in f.get("options", []):
                        out.append((f"o:{iid}/{f['id']}/{o['value']}", o["label"]))
                for r in i.get("rows", []):
                    if "detail" in r:
                        out.append((f"d:{iid}/{r['rowId']}", r["detail"]))
                    for a in r.get("actions", []):
                        out.append((f"a:{a['actionId']}", a["label"]))
                        if "confirmText" in a:
                            out.append((f"a:{a['actionId']}#confirmText", a["confirmText"]))
    return list(dict.fromkeys(out))


# ── by English text ──────────────────────────────────────────────────────

def _forms(text: str) -> list[str]:
    return [p.strip() for p in text.split("|")] if "|" in text else [text]


def _index(table: dict[str, str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for key, en in table.items():
        for form in _forms(en):
            found.setdefault(form, []).append(key)
    return found


LABEL_TEXT = _index(LABELS[EN])
for _key, _table in msl._TEXT.items():  # noqa: SLF001
    LABEL_TEXT.setdefault(_table[EN], []).append(_key)
DESKTOP_TEXT = _index(LOCALES[EN])
DESKTOP_TEXT_CI = _index({k: v.lower() for k, v in LOCALES[EN].items()})
TEMPLATES = []
for _key, _en in sorted(LOCALES[EN].items()):
    for _form in _forms(_en):
        _names = re.findall(r"\{(\w+)\}", _form)
        if _names and re.sub(r"\{\w+\}", "", _form).strip():
            _rx = "".join(r"(\d+)" if t.startswith("{") else re.escape(t) for t in re.split(r"(\{\w+\})", _form) if t)
            TEMPLATES.append((re.compile(f"^{_rx}$"), _names, _key))


def _most_common(words: list[str]) -> str:
    words = [w for w in words if w]
    return Counter(words).most_common(1)[0][0] if words else ""


def by_label_text(en: str, lang: str) -> str:
    return _most_common([word(k, lang) for k in sorted(LABEL_TEXT.get(en, []))])


def _desktop(key: str, lang: str, **params) -> str:
    found = LOCALES.get(lang, {}).get(key, "")
    if not found:
        return ""
    found = ms._plural(found, params.get("count", params.get("n")))  # noqa: SLF001
    return re.sub(r"\{(\w+)\}", lambda m: str(params.get(m.group(1), m.group(0))), found)


def by_desktop_text(en: str, lang: str) -> tuple[str, str]:
    w = _most_common([_desktop(k, lang) for k in sorted(DESKTOP_TEXT.get(en, []))])
    if w:
        return w, "desktop"
    w = _most_common([_desktop(k, lang) for k in sorted(DESKTOP_TEXT_CI.get(en.lower(), []))])
    if w:
        return w, "desktop-case"
    for rx, names, key in TEMPLATES:
        m = rx.match(en)
        if m:
            w = _desktop(key, lang, **{n: int(v) for n, v in zip(names, m.groups())})
            if w and "{" not in w:
                return w, f"template:{key}"
    return "", ""


def translate(key: str, en: str, lang: str, backend: dict, android_zh: dict, manual: dict) -> tuple[str, str]:
    if en in KEEP or VERSION.match(en):
        return en, "keep"
    if key in backend:
        label_key, params = backend[key]
        w = word(label_key, lang, **params)
        if w:
            return w, "id"
    if key.startswith("d:") and " · " in en:
        parts = [translate("", p, lang, backend, android_zh, manual) for p in en.split(" · ")]
        if all(w for w, _ in parts):
            return " · ".join(w for w, _ in parts), "parts"
    w = by_label_text(en, lang)
    if w:
        return w, "text"
    if lang == "zh-TW" and en in android_zh:
        return android_zh[en], "android"
    w, how = by_desktop_text(en, lang)
    if w:
        return w, how
    w = manual.get(lang, {}).get(en, "")
    return (w, "manual") if w else ("", "")


def build() -> tuple[dict, dict]:
    catalog = json.loads(DEMO.read_text("utf-8"))
    backend = backend_keys()
    android_zh = json.loads(ANDROID_ZH.read_text("utf-8"))
    manual = json.loads(MANUAL.read_text("utf-8"))
    strings = demo_strings(catalog)
    overlay: dict[str, dict[str, str]] = {}
    report: dict[str, dict] = {}
    for lang in LANGS:
        table: dict[str, str] = {}
        hows: Counter = Counter()
        missing: list[str] = []
        loose: list[str] = []
        hand: list[str] = []
        for key, en in strings:
            w, how = translate(key, en, lang, backend, android_zh, manual)
            if not w:
                missing.append(f"{key} = {en}")
                continue
            hows[how.split(":")[0]] += 1
            if how.startswith(("desktop", "template")):
                loose.append(f"{key} = {en} -> {w} ({how})")
            if how == "manual":
                hand.append(f"{key} = {en} -> {w}" + (" (same as English)" if w == en else ""))
            if w != en:
                table[key] = w
        overlay[lang] = table
        report[lang] = {"strings": len(strings), "sources": dict(hows), "english": missing, "loose": loose, "manual": hand}
    return overlay, report


def main() -> int:
    overlay, report = build()
    text = json.dumps(overlay, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if "--check" in sys.argv:
        return 0 if OUT.exists() and OUT.read_text("utf-8") == text else 1
    OUT.write_text(text, "utf-8")
    if "--report" in sys.argv:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
