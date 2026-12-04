"""Guard for package-local backend names at publish. backend.methods and
backend.events take main's rule plus `_` (0.2.52), the rule the App also loads
installed packages with: every name main accepted is unchanged, and snake_case
names the supervisor serves (plans.list_docs) can be declared. backend.agentTools[].method
must also be a name the App's backend supervisor accepts at activation
(isMethodName in src/main/plugins/pluginBackendSupervisor.ts). The TypeScript
twin is src/main/plugins/pluginBackendNameRule.test.ts."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from registry.manifest import ManifestError, parse_manifest

ROOT = Path(__file__).parents[3]
SUPERVISOR = (ROOT / "src" / "main" / "plugins" / "pluginBackendSupervisor.ts").read_text(encoding="utf-8")
NAMES = [
    "files.search", "files.index", "files.index_progress", "devmap.block.status", "search", "a", "a1", "a_b",
    "devmap.setStatus", "files.indexProgress", "Files.search", "files.", ".files", "files..search", "files.1x",
    "1files", "_files", "files-search", "files.search ", "files.search\n", "files/search", "fïles.search", "",
]


#: main's backend.methods / backend.events rule (origin/main 99c9ea32d), pinned.
MAIN_BACKEND_NAME = re.compile(r"^[a-z][a-zA-Z0-9]*(\.[a-z][a-zA-Z0-9]*)+$")
#: 0.2.52: main's rule plus `_`.
BACKEND_NAME = re.compile(r"^[a-z][a-zA-Z0-9_]*(\.[a-z][a-zA-Z0-9_]*)+$")


def _backend_name_accepts(name: str) -> bool:
    return BACKEND_NAME.fullmatch(name) is not None


@pytest.mark.parametrize("name", [n for n in NAMES if MAIN_BACKEND_NAME.fullmatch(n)], ids=repr)
def test_every_name_main_accepted_is_still_accepted(name: str) -> None:
    assert BACKEND_NAME.fullmatch(name) is not None


def _supervisor_accepts(name: str) -> bool:
    match = re.search(r"function isMethodName\(value: unknown\): value is string \{\n\s*return typeof value === 'string' && /(.+)/u\.test\(value\)", SUPERVISOR)
    assert match, "isMethodName changed shape; update this guard"
    return re.fullmatch(match.group(1).removeprefix("^").removesuffix("$"), name) is not None


def _manifest(methods: list[str], tool_method: str | None = None) -> dict:
    manifest = {
        "schemaVersion": 2, "apiVersion": "^1.0.0", "id": "acme.files", "name": "Files", "version": "1.0.0",
        "publisher": "acme", "permissions": {}, "marketplace": {"description": "Files.", "license": "MIT"},
        "backend": {"entry": "backend/files", "protocolVersion": 1, "activation": "startup", "methods": methods},
    }
    if tool_method is not None:
        manifest["backend"]["agentTools"] = [{
            "name": "files_run", "method": tool_method, "risk": "read", "title": "Run", "description": "Run it.",
            "inputSchema": {"type": "object"},
        }]
    return manifest


def _accepts(manifest: dict) -> bool:
    try:
        parse_manifest(json.loads(json.dumps(manifest)))
    except ManifestError:
        return False
    return True


@pytest.mark.parametrize("name", NAMES, ids=repr)
def test_backend_methods_take_main_rule_plus_underscore(name: str) -> None:
    assert _accepts(_manifest([name])) is _backend_name_accepts(name)


@pytest.mark.parametrize("name", [n for n in NAMES if n], ids=repr)
def test_agent_tool_methods_match_the_supervisor(name: str) -> None:
    # The method must also be declared (the backend name rule), so declare it beside a valid one.
    expected = _supervisor_accepts(name) and _backend_name_accepts(name)
    assert _accepts(_manifest(["files.search", name] if name != "files.search" else [name], name)) is expected


@pytest.mark.parametrize(
    ("provides", "accepted"),
    [
        (["plans.provisioning"], True),
        (["plans.history", "plans.provisioning"], True),
        ([], False),
        (["plans.other"], False),
        (["plans.history", "plans.history"], False),
        ("plans.history", False),
    ],
    ids=repr,
)
def test_backend_provides_takes_only_the_known_duties(provides: object, accepted: bool) -> None:
    # Plan P5: any package may declare it (the Host believes it only for a
    # first-party navide.plans); the Registry checks the shape main checks.
    manifest = _manifest(["files.search"])
    manifest["backend"]["provides"] = provides
    assert _accepts(manifest) is accepted


@pytest.mark.parametrize(
    ("sandbox", "accepted"),
    [("none", True), ("required", False), ("", False), (None, False), (False, False)],
    ids=repr,
)
def test_backend_sandbox_takes_only_none(sandbox: object, accepted: bool) -> None:
    # G8 (Navide 0.2.53+): any package may ask; publishing never refuses it,
    # the disclosure warns, and the App keeps a third-party backend sandboxed.
    manifest = _manifest(["files.search"])
    manifest["engines"] = {"navide": ">=0.2.53"}
    manifest["backend"]["sandbox"] = sandbox
    assert _accepts(manifest) is accepted


@pytest.mark.parametrize(
    ("engines", "api_version", "accepted"),
    [
        (None, "^1.0.0", False),
        ({"navide": ">=0.2.52"}, "^1.4.0", False),
        ({"navide": ">=0.2.53"}, "^1.0.0", True),
        ({"navide": "^0.2.60"}, "^1.0.0", True),
        # R1: apiVersion is not a stand-in; an App compares only its major.
        (None, "^1.5.0", False),
        (None, "1.6.0", False),
        ({"navide": ">=0.2.52"}, "^1.5.0", False),
        ({"navide": ">=0.2.53"}, "^1.5.0", True),
    ],
    ids=repr,
)
def test_backend_sandbox_requires_a_navide_that_parses_it(
    engines: dict | None, api_version: str, accepted: bool
) -> None:
    # G8 review: refused at publish, so a Navide before 0.2.53 (which rejects
    # the unknown key) is never offered the package.
    manifest = _manifest(["files.search"])
    manifest["apiVersion"] = api_version
    if engines is not None:
        manifest["engines"] = engines
    manifest["backend"]["sandbox"] = "none"
    assert _accepts(manifest) is accepted
    without = _manifest(["files.search"])
    without["apiVersion"] = api_version
    assert _accepts(without) is True
