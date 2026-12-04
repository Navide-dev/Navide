"""The chat-platform registry — one entry per platform, one line to register.

Adding a platform: create ``<id>.py`` from ``_template.py``, then add its id to
``PLATFORMS`` below and to ``hiddenimports`` in ``backend/agent_team_backend.spec``
(``test_pyinstaller_spec.py`` fails when they drift). ``test_channels_registry.py``
checks that every id imports and exposes a usable adapter.

Modules are imported lazily (``load_module``): a platform whose optional
dependency is missing degrades to "not available" instead of breaking every
other platform at import time. The tuple order is the display order and must
match the renderer registry in ``src/renderer/src/platform/channels/index.ts``.

Plugin platforms (0.2.53) are not modules: the Electron Host announces the
adapters installed plugins contribute, and ``plugin_bridge.PluginChannelAdapter``
forwards each adapter call to that plugin's backend through the Host.
"""

from __future__ import annotations

import importlib
import re
from dataclasses import dataclass
from types import ModuleType
from typing import Any

PLATFORMS: tuple[str, ...] = (
    "telegram",
    "discord",
    "slack",
    "feishu",
    "dingtalk",
    "matrix",
    "mattermost",
    "imessage",
)


#: Every platform a Navide plugin provides (API 1.5.0 ``contributes.channelAdapters``)
#: has an id of this shape: ``ext.<plugin id>.<adapter id>``. The prefix is reserved,
#: so a plugin platform can never take a built-in id, and the window recognizes a chat
#: sender of one (``ext.acme.chat.line:alice``) without knowing the list.
PLUGIN_PLATFORM_PREFIX = "ext."
_PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$")
_ADAPTER_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
# ext.<plugin id>.<adapter id> as a whole, so a name that merely starts with "ext." is not one.
_PLUGIN_PLATFORM_RE = re.compile(r"^ext\.[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)+\.[a-z][a-z0-9-]{0,31}$")
PLUGIN_PLATFORM_MAX_LEN = 160


@dataclass(frozen=True)
class PluginField:
    key: str
    label: str
    secret: bool
    optional: bool = False


@dataclass(frozen=True)
class PluginPlatform:
    """A chat platform a Navide plugin's backend speaks, as the Host announced it."""

    platform: str  # ext.<plugin id>.<adapter id>
    plugin_id: str
    plugin_version: str
    adapter_id: str
    display_name: str
    text_limit: int
    edit: bool
    typing: bool
    fields: tuple[PluginField, ...]
    #: The hosts the bot's credential is sent to (the adapter's declaration).
    hosts: tuple[str, ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "plugin_id": self.plugin_id, "plugin_version": self.plugin_version,
            "adapter_id": self.adapter_id, "display_name": self.display_name,
            "fields": [{"key": f.key, "label": f.label, "secret": f.secret, "optional": f.optional}
                       for f in self.fields],
            "hosts": list(self.hosts),
        }


# What the Host last announced; replaced whole on every announcement.
_plugin_platforms: dict[str, PluginPlatform] = {}


def plugin_platform_id(plugin_id: str, adapter_id: str) -> str:
    return f"{PLUGIN_PLATFORM_PREFIX}{plugin_id}.{adapter_id}"


def is_plugin_platform(platform: str) -> bool:
    """Whether ``platform`` has the shape of a plugin platform (announced or not)."""
    return len(platform) <= PLUGIN_PLATFORM_MAX_LEN and _PLUGIN_PLATFORM_RE.match(platform) is not None


def plugin_platform(platform: str) -> PluginPlatform | None:
    return _plugin_platforms.get(platform)


def plugin_platforms() -> tuple[PluginPlatform, ...]:
    return tuple(_plugin_platforms[p] for p in sorted(_plugin_platforms))


def set_plugin_platforms(platforms: list[PluginPlatform]) -> None:
    global _plugin_platforms
    _plugin_platforms = {p.platform: p for p in platforms}


def all_platforms() -> tuple[str, ...]:
    """The built-in platforms in display order, then every announced plugin platform."""
    return PLATFORMS + tuple(sorted(_plugin_platforms))


def parse_plugin_platform(raw: Any, plugin_version: str = "") -> PluginPlatform | None:
    """One announced adapter, checked field by field; None when anything is off."""
    if not isinstance(raw, dict):
        return None
    plugin_id, adapter_id = raw.get("plugin_id"), raw.get("adapter_id")
    version = raw.get("plugin_version", plugin_version)
    name, limit = raw.get("display_name"), raw.get("text_limit")
    if not (isinstance(plugin_id, str) and _PLUGIN_ID_RE.match(plugin_id)
            and isinstance(adapter_id, str) and _ADAPTER_ID_RE.match(adapter_id)
            and isinstance(version, str) and len(version) <= 64
            and isinstance(name, str) and 0 < len(name.strip()) <= 40
            and isinstance(limit, int) and not isinstance(limit, bool) and 200 <= limit <= 65536):
        return None
    platform = plugin_platform_id(plugin_id, adapter_id)
    if len(platform) > PLUGIN_PLATFORM_MAX_LEN:
        return None
    fields: list[PluginField] = []
    raw_fields = raw.get("fields")
    if not isinstance(raw_fields, list) or len(raw_fields) > 8:
        return None
    for f in raw_fields:
        if not isinstance(f, dict):
            return None
        key, label = f.get("key"), f.get("label")
        if not (isinstance(key, str) and re.match(r"^[a-z][a-z0-9_]{0,31}$", key)
                and isinstance(label, str) and 0 < len(label.strip()) <= 60
                and isinstance(f.get("secret", False), bool) and isinstance(f.get("optional", False), bool)):
            return None
        if key in ("account", "name", "secret_hint") or any(x.key == key for x in fields):
            return None
        fields.append(PluginField(key, label.strip(), bool(f.get("secret", False)), bool(f.get("optional", False))))
    raw_hosts = raw.get("hosts", [])
    if not (isinstance(raw_hosts, list) and len(raw_hosts) <= 8
            and all(isinstance(h, str) and re.match(r"^[a-z0-9.-]{1,253}$", h) for h in raw_hosts)):
        return None
    return PluginPlatform(
        platform=platform, plugin_id=plugin_id, plugin_version=version, adapter_id=adapter_id,
        display_name=name.strip(), text_limit=limit,
        edit=raw.get("edit") is True, typing=raw.get("typing") is True, fields=tuple(fields),
        hosts=tuple(raw_hosts),
    )


def is_platform(platform: str) -> bool:
    return platform in PLATFORMS or platform in _plugin_platforms


def load_module(platform: str) -> ModuleType | None:
    """The adapter module of a registered platform, or None if unknown or not importable."""
    if platform not in PLATFORMS:
        return None
    try:
        return importlib.import_module(f"{__package__}.{platform}")
    except ImportError:
        return None
