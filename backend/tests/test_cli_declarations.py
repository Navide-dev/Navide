"""The vendor modules build on the launch declarations.

``cli_declarations.json`` (in the backend package) holds the launch and resume
part of each CLI's declaration in ``native/navide-cli-runtime/src/vendors/``;
the crate's ``tests/checked_in.rs`` holds it (and the frontend's copy) to that
source, so these tests need no Rust toolchain. That the registry answers what
the recording holds is ``test_main_recording.py``.
"""

from __future__ import annotations

import importlib
import sys

import pytest

from agent_team_backend.cli_vendors import _declared, registry

KEYS = sorted(_declared.declarations())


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


def test_only_codex_is_interrupted_by_another_byte() -> None:
    # The registry names an interrupt key only when it is not ^C (codex: Esc).
    assert {key: spec.interrupt_key for key, spec in registry.VENDORS.items() if spec.interrupt_key} == {
        "codex": b"\x1b"}
