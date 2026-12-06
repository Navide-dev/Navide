"""The registry still answers what it answered on main.

``record_main.py`` wrote ``cli_declarations_main.json`` and
``native_memory_sources_main.json`` on main (``3f38ece98``). Rendered again
here, in process, from the code as it is now, they must be the same bytes:
labels, registry order, launch fields, the session id each saved command
names, and the instruction-file table, row by row and in order.
"""

from __future__ import annotations

from tests import record_main


def test_launch_and_resume_are_as_recorded_on_main() -> None:
    assert record_main.cli_declarations() == record_main.CLI_FILE.read_text(encoding="utf-8"), (
        "cli_declarations_main.json differs from what the registry answers: see record_main.py"
    )


def test_the_instruction_file_table_is_as_recorded_on_main() -> None:
    assert record_main.memory_sources() == record_main.MEMORY_FILE.read_text(encoding="utf-8"), (
        "native_memory_sources_main.json differs from native_memory.MEMORY_SOURCES: see record_main.py"
    )
