"""Core features that used to be wrapped as built-in backend plugins.

Shipped Log (``ship_log_*`` tools) and managed Skills (``skills_*`` tools and
the pane spawn wiring) are part of Navide itself: they ship with every build,
the user cannot remove them, and no third party can use the plugin API they
were wrapped in. They are wired here directly, keeping the isolation the
plugin host gave them: a failure in one is logged and never blocks the other,
backend startup or a pane spawn.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

#: Whether the skills wiring started. As under the plugin host, a skills
#: start that failed leaves no spawn wiring and no ``skills_*`` tools.
_skills_started = False


def activate() -> None:
    """Start the skills wiring: pane spawns get the managed skills shims."""
    global _skills_started
    try:
        from agent_team_backend.skills import skills_wiring

        skills_wiring.set_active(True)
    except Exception as err:  # noqa: BLE001 - never block backend startup
        log.warning("skills wiring failed to start: %s", err)
        return
    _skills_started = True


def deactivate() -> None:
    """Stop the skills wiring (backend shutdown)."""
    global _skills_started
    if not _skills_started:
        return
    _skills_started = False
    try:
        from agent_team_backend.skills import skills_wiring

        skills_wiring.set_active(False)
    except Exception as err:  # noqa: BLE001
        log.warning("skills wiring failed to stop: %s", err)


def install_mcp_tools(server: Any) -> list[str]:
    """Add the ``ship_log_*`` then the ``skills_*`` tools to the core MCP server.

    Must run after the Plans tools and before the server's session manager is
    built, the order and the moment the plugin host used, so tools/list is
    unchanged. A failing installer is isolated. Returns the features whose
    tools were installed.
    """
    from agent_team_backend.shipped_log import ship_log_tools
    from agent_team_backend.skills import skills_tools

    installed: list[str] = []
    for feature, installer in (("shipped-log", ship_log_tools.install), ("skills", skills_tools.install)):
        if feature == "skills" and not _skills_started:
            continue
        try:
            installer(server)
        except Exception as err:  # noqa: BLE001 - isolate one feature's failure
            log.warning("%s failed to install MCP tools: %s", feature, err)
            continue
        installed.append(feature)
    return installed


def apply_spawn_wiring(
    agent_key: str,
    command: Any,
    port: int | None,
    pane_id: str = "",
    env: dict[str, str] | None = None,
    cwd: str = "",
) -> Any:
    """Point one pane spawn at the managed skills library. A failure leaves
    the command as it was: a spawn must never break over skills wiring."""
    if not _skills_started:
        return command
    try:
        from agent_team_backend.skills import skills_wiring

        return skills_wiring.wire_command(
            agent_key, command, port, pane_id, env if env is not None else {}, cwd,
        )
    except Exception as err:  # noqa: BLE001
        log.warning("skills spawn wiring failed: %s", err)
        return command
