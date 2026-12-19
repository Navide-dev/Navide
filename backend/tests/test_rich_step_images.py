"""Screenshots as part of a Formatted-view step: an image a tool returned
(a browser tool's screenshot), and a screenshot file a call wrote (an
ego-browser script's `screenshot({ path })`), each a file `rich.image` may
read; nothing for a call that names no file that exists."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from agent_team_backend import rich_images
from agent_team_backend.cli_vendors.claude import _user_entries
from agent_team_backend.log_readers.base import tool_call_entry


def test_a_screenshot_a_tool_returned_is_its_result_s_image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    data = base64.b64encode(b"\x89PNG fake").decode()
    content = [{"type": "tool_result", "tool_use_id": "t1", "content": [
        {"type": "text", "text": "Screenshot of /checkout"},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}},
    ]}]
    (entry,) = _user_entries(content, "")
    assert entry["output"] == "Screenshot of /checkout\n[Image]"
    assert Path(entry["image"]).read_bytes() == b"\x89PNG fake"
    assert rich_images.read(entry["image"])["ok"] is True


def test_a_result_with_no_image_has_none() -> None:
    (entry,) = _user_entries([{"type": "tool_result", "tool_use_id": "t1", "content": "done"}], "")
    assert "image" not in entry


def test_a_shot_file_a_call_wrote_is_its_image(tmp_path: Path) -> None:
    shot = tmp_path / "checkout.png"
    shot.write_bytes(b"png")
    script = f'ego-browser nodejs <<EOF\nawait page.screenshot({{ path: "{shot}" }})\nEOF'
    entry = tool_call_entry("t1", "Bash", {"command": script})
    assert entry["image"] == str(shot)
    assert rich_images.read(str(shot))["ok"] is True
    # A file that is not there, or a path in a call that takes no screenshot: nothing.
    assert "image" not in tool_call_entry("t2", "Bash", {"command": f'screenshot --path "{tmp_path}/gone.png"'})
    assert "image" not in tool_call_entry("t3", "Read", {"file_path": str(shot)})


def test_a_codex_tool_output_image_is_its_result_s_image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_team_backend.cli_vendors.codex import _tool_item_entry

    monkeypatch.setenv("AGENT_TEAM_DATA_DIR", str(tmp_path / "data"))
    data = base64.b64encode(b"\x89PNG codex").decode()
    entry = _tool_item_entry({"type": "custom_tool_call_output", "call_id": "c1", "output": [
        {"type": "input_text", "text": "Viewed checkout.png"},
        {"type": "input_image", "image_url": f"data:image/png;base64,{data}", "detail": "high"},
    ]})
    assert entry is not None
    assert entry["output"] == "Viewed checkout.png"
    assert Path(entry["image"]).read_bytes() == b"\x89PNG codex"


def test_a_codex_text_only_output_list_reads_as_its_text() -> None:
    from agent_team_backend.cli_vendors.codex import _tool_item_entry

    entry = _tool_item_entry({"type": "function_call_output", "call_id": "c1", "output": [
        {"type": "input_text", "text": "line one"}, {"type": "input_text", "text": "line two"},
    ]})
    assert entry is not None
    assert entry["output"] == "line one\nline two"
    assert "image" not in entry
