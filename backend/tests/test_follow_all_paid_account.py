"""cli_account_switch follow_all while the active claude account is an API key,
from the agent's call to the account each pane is opened on again.

Real here: the tool, the accounts file, the failover service, the request to the
window and its answer, and ``terminal.create``. The window's part is App.vue's own
functions, run by node; only what closes and opens a pane is replaced, by
``REBUILD``, which sends what the window would send. Logins and key are made up and
no CLI runs. Without node or the packages of the repository this is skipped: the
two halves are then still covered by test_mcp_account_switch.py and
App.accountFollowAll.test.ts."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent_team_backend import agent_messaging, api_key_accounts, app
from agent_team_backend.account_switch_log import AccountSwitchLog
from agent_team_backend.db import Database
from agent_team_backend.mcp_server import server
from tests.test_app_cli_profiles import (  # noqa: F401 — pytest fixtures
    FakeAttribution,
    _session,
    _stub_agent_cli_probe,
    spawn_stubs,
)
from tests.test_automatic_switch_and_api_keys import _Accounts, accounts  # noqa: F401 — pytest fixture
from tests.test_claude_account_dir_spawn import _spawn
from tests.test_mcp_account_switch import _clean_registry, _ctx  # noqa: F401 — pytest fixture

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(
    not NODE or not (ROOT / "node_modules/typescript").is_dir() or not (ROOT / "node_modules/vue").is_dir(),
    reason="needs node and the packages of the repository",
)

#: What the pane's record turns into when it is opened again (rebuildPaneViaResume
#: and spawnPane), with the lines of App.vue that say so.
REBUILD = """
async (id, o) => {
  if (o.heldBeforeKill()) return 'busy'
  const pane = panes.value.find((p) => p.id === id)
  sent.push({ profile_id: o.profileId, ...(o.profileId === '' ? { follow_login: true } : {}),
    reopened_from: pane.profileId ?? '', reopen_reason: o.reopenReason ?? (o.byUser ? 'user-rebuild' : undefined) })
  o.onReplaced(id)
}"""
SAYS_SO = (
    "followLogin: opts?.profileId === '',",
    "reopenedFrom: snap.profileId ?? '',",
    "reopenReason: opts?.byUser && (opts.reopenReason ?? 'agent-rebuild') === 'agent-rebuild' ? 'user-rebuild' : opts?.reopenReason,",
    "...(opts.followLogin ? { follow_login: true } : {}),",
    "...(opts.reopenedFrom !== undefined ? { reopened_from: opts.reopenedFrom, reopen_reason: opts.reopenReason ?? '' } : {}),",
)
WINDOW = r"""
const { createRequire } = require('node:module')
const { readFileSync } = require('node:fs')
const { root, args, accounts, fixed } = JSON.parse(readFileSync(0, 'utf8'))
const load = createRequire(root + '/package.json')
const ts = load('typescript')
const compile = (code) => ts.transpileModule(code, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText
const settings = { settingsGet: (_key, fallback) => fallback, settingsSet: () => {}, onSettingsChanged: () => () => {} }
const lib = (name) => {
  const module = { exports: {} }
  new Function('module', 'exports', 'require', compile(readFileSync(`${root}/src/renderer/src/lib/${name}.ts`, 'utf8')))(
    module, module.exports, (id) => id.startsWith('./') ? lib(id.slice(2)) : id === '@navide/plugin-ui/shared' ? settings : load(id))
  return module.exports
}
const vue = readFileSync(root + '/src/renderer/src/App.vue', 'utf8')
const source = load('vue/compiler-sfc').parse(vue).descriptor.scriptSetup.content
const ast = ts.createSourceFile('App.ts', source, ts.ScriptTarget.Latest, true)
const names = ['followAllAccountPanes', 'queuePaneFollow', 'unfixAgentPaneAccount', 'followSessions', 'followPaneNow',
  'paneAccountFixed', 'switchRestartsSettling', 'trackSwitchRestart', 'restartSeat', 'returnRestartSeat', 'claudeKeyClosedToAgents']
const js = compile(names.map((name) => ast.statements.find((n) => ts.isFunctionDeclaration(n) && n.name?.text === name).getText(ast)).join('\n'))
const sent = []
const following = new Set()
const panes = { value: fixed.map((profileId, i) => ({
  id: `p${i}`, agentKey: 'claude', realized: true, profileId, workspacePath: '/ws', session: `s${i}` })) }
const queue = lib('accountSwitchQueue').createAccountSwitchQueue({ setTimer: () => 0, clearTimer: () => undefined })
const scope = {
  panes, planFollowAll: lib('accountFollowAll').planFollowAll, isAccountFixed: lib('accountFollowPanes').isAccountFixed,
  SWITCH_RESTART_PARALLEL: 3, RESUME_BOOT_MAX_MS: 1, accountSwitchQueue: queue,
  cliProfilesApi: { ensureLoaded: async () => {}, loaded: { value: true }, defaultProfileId: () => accounts.defaults.claude ?? null,
    profilesForAgent: (agent) => accounts.profiles.filter((p) => p.agentKey === agent) },
  accountFollow: { has: (id) => following.has(id), add: (id) => following.add(id), remove: (id) => following.delete(id) },
  followDirSignedIn: () => true, followPaneInput: (p) => ({ name: p.id }), followAccountLabel: (id) => id, followPaneBusy: () => false,
  acp: { owns: () => false }, paneResumeSessionId: (p) => p.session, paneRefs: {}, accountReadingSpent: () => false,
  tellPanesOffLogin: () => {}, switchRestartedAt: new Map(), switchRestartStartedAt: new Map(), resumeTypingHeld: () => false,
  switchToastContext: () => ({}), onQueuedAccountSwitchSettled: () => () => {}, sleep: async () => {},
  backend: { send: async () => ({ payload: { granted: true } }) },
  rebuildCarrying: %s,
  FOLLOW_SWITCH_AGENT: 'claude', DEFAULT_SLOT_ID: '__default__', sent,
}
const run = new Function(...Object.keys(scope), js + '\nreturn followAllAccountPanes')(...Object.values(scope))
run(args, 'pa').then(async (result) => {
  await queue.tick()
  process.stdout.write(JSON.stringify({ result, sent }))
})
""" % REBUILD


@pytest.fixture
def window(
    accounts: _Accounts, spawn_stubs: FakeAttribution, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> SimpleNamespace:
    """One main window with a pane fixed to login A and one fixed to login B, both with quota."""
    source = (ROOT / "src/renderer/src/App.vue").read_text(encoding="utf-8")
    for line in SAYS_SO:
        assert line in source, "REBUILD no longer sends what the window sends"
    accounts.h.headroom_reading("claude", accounts.a)
    accounts.h.headroom_reading("claude", accounts.b)
    monkeypatch.setattr(app, "account_switch_log", AccountSwitchLog(Database(tmp_path / "log.db")))
    agent_messaging.register("pa", "builder", "/ws", agent_key="claude")
    world = SimpleNamespace(sent=[], asked=0)

    async def to_window(_session: Any, event: dict[str, Any]) -> bool:
        payload = event["payload"]
        assert payload["action"] == "ui.accounts.switch"
        world.asked += 1
        node = await asyncio.create_subprocess_exec(
            str(NODE), "-e", WINDOW, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await node.communicate(json.dumps({
            "root": ROOT.as_posix(), "args": payload["args"], "accounts": accounts.store.list(), "fixed": [accounts.a, accounts.b],
        }).encode())
        assert node.returncode == 0, err.decode()
        answer = json.loads(out)
        world.sent += answer["sent"]
        assert server._ui_invoke_pending.resolve(payload["request_id"], {"ok": True, "result": answer["result"]})
        return True

    monkeypatch.setattr(app, "main_window_sessions", lambda: ["w1"])
    monkeypatch.setattr(app, "unicast_to", to_window)
    return world


async def _follow_all(accounts: _Accounts, window: SimpleNamespace) -> tuple[dict[str, Any], list[str]]:  # noqa: F811
    """The tool's answer, and the account each pane was opened on again."""
    out = await server.cli_account_switch(_ctx(), agent="claude", profile_id="", reason="user asked", follow_all=True)
    names = {accounts.a: "A", accounts.b: "B", accounts.key: "key"}
    created = [await _spawn(_session(), metadata=metadata) for metadata in window.sent]
    return out, [names[c["metadata"]["profile_id"]] for c in created]


async def test_no_pane_goes_to_a_key_agents_may_not_use(accounts: _Accounts, window: SimpleNamespace) -> None:  # noqa: F811
    accounts.store.set_default("claude", accounts.key)

    out, opened = await _follow_all(accounts, window)

    assert opened == [] and window.asked == 1
    assert (out["ok"], out["status"], out["error_code"]) == (False, "api-key-account", "api-key-account")
    assert (out["marked"], out["restarting"], out["waiting"]) == ([], [], [])
    assert "nothing was changed" in out["error"] and accounts.key in out["error"]


async def test_panes_go_to_a_key_the_user_lets_agents_use(accounts: _Accounts, window: SimpleNamespace) -> None:  # noqa: F811
    accounts.store.set_default("claude", accounts.key)
    api_key_accounts.update(accounts.key, {"allowAgents": True})

    out, opened = await _follow_all(accounts, window)

    assert opened == ["key", "key"]
    assert (out["ok"], out["status"], len(out["restarting"])) == (True, "accepted", 2)


async def test_panes_go_to_the_active_login_as_before(accounts: _Accounts, window: SimpleNamespace) -> None:  # noqa: F811
    out, opened = await _follow_all(accounts, window)

    assert opened == ["A", "A"]
    assert (out["ok"], out["status"], len(out["restarting"])) == (True, "accepted", 2)
