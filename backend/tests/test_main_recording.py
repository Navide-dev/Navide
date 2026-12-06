"""The registry still answers what it answered on main.

``record_main.py`` wrote ``cli_declarations_main.json`` on main
(``3f38ece98``). Rendered again here, in process, from the code as it is now,
it must be the same bytes: labels, registry order, launch fields, and the
session id each saved command names.
"""

from __future__ import annotations

from tests import record_main


def test_launch_and_resume_are_as_recorded_on_main() -> None:
    assert record_main.cli_declarations() == record_main.CLI_FILE.read_text(encoding="utf-8"), (
        "cli_declarations_main.json differs from what the registry answers: see record_main.py"
    )
