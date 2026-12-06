"""The launch declarations are the one source for launch and resume.

``cli_declarations.json`` (in the backend package) is what
``navide-cli-runtime declarations launch`` prints; the vendor registry is
built from it, and the frontend's agent specs from the same output as a typed
constant (``agents/_cli_declarations.ts``). The crate's ``tests/checked_in.rs``
holds both copies to the Rust source, so these tests need no Rust toolchain.

That the registry still answers what it answered on main is
``test_main_recording.py``.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

from agent_team_backend.cli_vendors import _declared, registry
from tests import record_main

KEYS = sorted(_declared.declarations())

#: The same output as a typed constant, inside the frontend module that reads
#: it (plugin-shell imports nothing from outside itself).
FRONTEND_FILE = (Path(__file__).resolve().parents[2] / "src" / "renderer" / "src" / "platform" / "plugin-shell"
                 / "agents" / "_cli_declarations.ts")
_REGENERATE = "run `NAVIDE_DECLARATIONS_WRITE=1 cargo test --test checked_in` in native/navide-cli-runtime"


def test_every_registered_cli_is_declared_once() -> None:
    assert KEYS == sorted(registry.VENDORS)


def test_every_spec_builds_from_its_module_and_its_declaration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each vendor module spreads ``**declared(key)`` into its ``VendorSpec``.
    A field the module still set itself as well would raise ``TypeError: got
    multiple values for keyword argument`` when the module is imported. Here
    the registry and every vendor module are imported afresh (the copies the
    other tests use are put back afterwards), and nothing raises."""
    package = sys.modules["agent_team_backend.cli_vendors"]
    for key in [*KEYS, "registry"]:
        name = f"agent_team_backend.cli_vendors.{key}"
        if name in sys.modules:
            monkeypatch.delitem(sys.modules, name)
        if hasattr(package, key):
            monkeypatch.setattr(package, key, getattr(package, key))
    fresh = importlib.import_module("agent_team_backend.cli_vendors.registry")
    assert fresh is not registry
    assert sorted(fresh.VENDORS) == KEYS
    for key, spec in fresh.VENDORS.items():
        assert spec.label == _declared.declared(key)["label"]


@pytest.mark.parametrize("key", KEYS)
def test_the_registry_holds_what_is_declared(key: str) -> None:
    spec = registry.VENDORS[key]
    declared = _declared.declared(key)
    for name, value in declared.items():
        if name == "resume_id_from_command":
            assert (spec.resume_id_from_command is None) == (value is None)
            continue
        assert getattr(spec, name) == value, name
    for command in record_main.corpus(key)[::37]:
        got = spec.resume_id_from_command(command) if spec.resume_id_from_command else ""
        assert got == _declared.resume_id(key, command), command


def test_backend_and_frontend_read_the_same_declarations() -> None:
    """The frontend's constant is the backend's JSON."""
    _header, marker, body = FRONTEND_FILE.read_text(encoding="utf-8").partition("export default ")
    assert marker, f"{FRONTEND_FILE.name} exports no default"
    assert body == _declared.FILE.read_text(encoding="utf-8").rstrip("\n") + " as const\n", \
        f"{FRONTEND_FILE.name} is not {_declared.FILE.name}: {_REGENERATE}"


def test_the_registry_and_menu_orders_are_declared() -> None:
    """Every CLI has its own place in both lists the app builds."""
    orders = [entry["order"] for entry in _declared.declarations().values()]
    for name in ("menu", "registry"):
        places = [order[name] for order in orders]
        assert len(set(places)) == len(places) == len(KEYS), name


def test_only_codex_is_interrupted_by_another_byte() -> None:
    # The registry names an interrupt key only when it is not ^C (codex: Esc).
    assert {key: spec.interrupt_key for key, spec in registry.VENDORS.items() if spec.interrupt_key} == {
        "codex": b"\x1b"}
