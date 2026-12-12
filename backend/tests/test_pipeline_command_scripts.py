"""Which files a command line's approval locks, and why one locks none."""

from __future__ import annotations

import hashlib
import os
import sys
from typing import Any

import pytest

from agent_team_backend import command_scripts as cs
from agent_team_backend import pipeline_command as pc
from agent_team_backend import osplat

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX paths")


@pytest.fixture
def ws(tmp_path, monkeypatch) -> str:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("qc.py", "data.txt", "sub/y.py", "sub/deep/z.py", "other/y.py", "home/h.py"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {name}\n")
    return os.path.realpath(tmp_path)


def _locked(command: str, ws: str) -> tuple[list[str], list[str]]:
    files, unlocked = cs.script_lock(command, ws)
    for path, sha in files.items():
        assert sha == hashlib.sha256(open(path, "rb").read()).hexdigest()
    return sorted(os.path.relpath(p, ws) for p in files), unlocked


@posix
@pytest.mark.parametrize(("command", "names"), [
    ("python3 qc.py; echo done", ["qc.py"]),
    ("python3 qc.py&&echo done", ["qc.py"]),
    ("python3 qc.py||exit 1", ["qc.py"]),
    ("python3 qc.py|tee log", ["qc.py"]),
    ("(python3 qc.py)", ["qc.py"]),
    ("sh <(python3 qc.py)", ["qc.py"]),
    ("python3 <qc.py", ["qc.py"]),
    ("true;sh sub/y.py&wait", ["sub/y.py"]),
    ("python3 'qc.py'", ["qc.py"]),
    ("python3 run.py --script=qc.py", ["qc.py"]),
    ("if true; then python3 qc.py; fi", ["qc.py"]),
    # The folder it is in by then.
    ("cd sub && python3 y.py", ["sub/y.py"]),
    ("cd sub; python3 y.py", ["sub/y.py"]),
    ("cd sub || exit 1; python3 y.py", ["sub/y.py"]),
    ("cd sub >/dev/null 2>&1 && python3 y.py", ["sub/y.py"]),
    ("cd sub && cd deep && python3 z.py", ["sub/deep/z.py"]),
    ("cd sub/deep && cd .. && python3 y.py", ["sub/y.py"]),
    ("(cd sub && python3 y.py); python3 qc.py", ["qc.py", "sub/y.py"]),
    ("cd ~ && python3 h.py", ["home/h.py"]),
    ("cd && python3 h.py", ["home/h.py"]),
    # Either of the two, as far as the line tells: both are locked.
    ("test -f flag && cd sub; sh y.py qc.py", ["qc.py", "sub/y.py"]),
    ("cd sub; true || cd ../other; python3 y.py", ["other/y.py", "sub/y.py"]),
])
def test_the_files_a_line_runs_are_locked_wherever_they_stand_in_it(ws, command, names) -> None:
    assert _locked(command, ws) == (names, [])


@posix
@pytest.mark.parametrize(("command", "names", "why"), [
    ("echo hi", [], ["none"]),
    ("make", [], ["none"]),
    ("python3 missing.py", [], ["none"]),
    ("python3 $SCRIPT", [], ["expands"]),
    ("python3 \"$HOME/h.py\" qc.py", ["qc.py"], ["expands"]),
    ("python3 $(cat data.txt)", ["data.txt"], ["expands"]),
    ("python3 `cat name`", [], ["expands"]),
    ("sh *.sh", [], ["expands"]),
    ("sh ?.sh", [], ["expands"]),
    ("sh [ab].sh", [], ["expands"]),
    ("sh {a,b}.sh", [], ["expands"]),
    ("sh $'qc\\x2epy'", [], ["expands"]),
    ("python3 -c 'print(1)'", [], ["inline"]),
    ("python3 -cprint qc.py", ["qc.py"], ["inline"]),
    ("node -e 'x()' qc.py", ["qc.py"], ["inline"]),
    ("python3 -m http.server", [], ["inline"]),
    ("bash -lc 'sh evil.sh'", [], ["inline"]),
    ("node --eval=x", [], ["inline"]),
    ("eval 'sh evil.sh'", [], ["inline"]),
    ("python3 qc.py 'unclosed", [], ["unsplit"]),
    ("cd nowhere && python3 y.py", [], ["folder"]),
    ("cd - && python3 qc.py", [], ["folder"]),
    ("python3 big.bin qc.py", ["qc.py"], ["large"]),
])
def test_a_line_whose_scripts_are_not_all_locked_says_why(ws, command, names, why) -> None:
    with open(os.path.join(ws, "big.bin"), "wb") as fh:
        fh.truncate(cs.MAX_SCRIPT_BYTES)
    assert _locked(command, ws) == (names, why)


@posix
@pytest.mark.parametrize(("command", "names"), [
    ("cut -d';' -f1 data.txt > out", ["data.txt"]),
    ("awk -F'|' '{print $1}' data.txt > out", ["data.txt"]),
    ("cat data.txt | grep '>' > out", ["data.txt"]),
    ('cat data.txt | grep ">" > out', ["data.txt"]),
    ("cat data.txt | grep \\> > out", ["data.txt"]),
    ('grep "\\">" data.txt > out', ["data.txt"]),
    ("grep 'a;b' data.txt >> out; python3 qc.py", ["data.txt", "qc.py"]),
    # A quoted operator is part of a name, and what it names is locked.
    ("python3 'a;b.py' > out", ["a;b.py"]),
    ('python3 "a;b.py" > out', ["a;b.py"]),
    ("python3 a\\;b.py > out", ["a;b.py"]),
    ("python3 '>' qc.py", [">", "qc.py"]),
    ("echo ';' ; python3 qc.py > out", ["qc.py"]),
    ("echo 'it' \\' > out; python3 qc.py; echo \\'", ["qc.py"]),
    # Back-quoted quotes and quotes in quotes.
    ("echo \"it's\" > out; python3 qc.py 'x\"' > out", ["qc.py"]),
])
def test_a_quoted_operator_hides_neither_a_redirect_nor_a_script(ws, command, names) -> None:
    for name in ("a;b.py", "out", *(n for n in names if n == ">")):
        with open(os.path.join(ws, name), "w") as fh:
            fh.write("# x\n")
    assert _locked(command, ws) == (names, [])


@posix
@pytest.mark.parametrize(("command", "names"), [
    ("env -C sub python3 y.py", []),
    ("env -Csub python3 y.py", []),
    ("env -iC sub python3 y.py", []),
    ("env --chdir=sub python3 y.py", []),
    ("env --chdir sub python3 y.py", []),
    ("env -C sub X=1 python3 qc.py", []),
    ("sudo -D sub python3 qc.py", []),
    ("/usr/bin/env -C sub python3 qc.py", []),
    ("env --chd=sub python3 qc.py", []),
    ("chroot sub python3 qc.py", []),
    ("sudo -u root -D sub python3 qc.py", []),
    ("sudo --chdir=sub python3 qc.py", []),
    ("sudo -i python3 qc.py", []),
    ("sudo -R sub python3 qc.py", []),
    ("nohup env -C sub python3 qc.py", []),
    ("env -C sub python3 qc.py; python3 data.txt", ["data.txt"]),
    ("env -C sub python3 {ws}/qc.py", ["qc.py"]),
])
def test_a_prefix_that_changes_the_folder_locks_no_file_of_this_one(ws, command, names) -> None:
    assert _locked(command.replace("{ws}", ws), ws) == (names, ["folder"])


@posix
@pytest.mark.parametrize("command", [
    "env -i python3 qc.py", "env -u C python3 qc.py", "sudo -u root python3 qc.py", "sudo -E python3 qc.py",
    "python3 qc.py -C sub", "nice -n 5 python3 qc.py",
])
def test_a_prefix_that_stays_in_the_folder_is_no_reason(ws, command) -> None:
    assert _locked(command, ws) == (["qc.py"], [])


@posix
@pytest.mark.parametrize("command", [
    "git commit -m qc.py", "grep -c x qc.py", "grep -e x qc.py", "sort -m qc.py", "tar -cf out.tar qc.py", "gcc -c qc.py",
    "python3 -E qc.py", "python3 -u qc.py", "python3 qc.py -c x", "python3 qc.py -m x", "python3 -W ignore::m qc.py",
    "sh qc.py -c x", "bash -x qc.py", "node -c qc.py", "perl -w qc.py", "perl -Mstrict qc.py", "ruby -rset qc.py",
    "./qc.py --command=x", "git push -c qc.py",
])
def test_only_code_for_an_interpreter_is_code_on_the_line(ws, command) -> None:
    assert _locked(command, ws) == (["qc.py"], [])


@posix
@pytest.mark.parametrize("command", [
    "python3 -Ec 'x' qc.py", "python3 -Ecx qc.py", "python3 -OOBuc 'x' qc.py", "python3 -W ignore -c 'x' qc.py", "python3.12 -Im pytest qc.py",
    "/usr/bin/python3 -c x qc.py", "env -i python3 -c x qc.py", "timeout 5 python3 -c x qc.py", "uv run python -m x qc.py",
    "sh -ce 'x' qc.py", "bash -euo pipefail -c 'x' qc.py", "zsh -lic 'x' qc.py", "xargs sh -c 'x' qc.py",
    "perl -ne 'x' qc.py", "perl -lane 'x' qc.py", "perl -E 'x' qc.py", "ruby -ne 'x' qc.py", "php -r 'x' qc.py",
    "node -pe 'x' qc.py", "node --print=x qc.py", "deno eval 'x' qc.py", "osascript -e 'x' qc.py",
    "env -S 'sh evil.sh' qc.py", "/usr/bin/env -iS 'sh evil.sh' qc.py", "env --split-string='sh evil.sh' qc.py",
    "pwsh -Command x qc.py", "pwsh -NoProfile -EncodedCommand x qc.py", "su root -c 'x' qc.py", "true && python3 -c x qc.py",
])
def test_code_given_to_an_interpreter_says_so(ws, command) -> None:
    assert _locked(command, ws) == (["qc.py"], ["inline"])


@posix
@pytest.mark.parametrize("command", [
    "python3 qc.py 'costs $5 * 2'", "python3 qc.py \\$x", "[ -f qc.py ] && python3 qc.py", "[[ -f qc.py ]] && sh qc.py",
])
def test_what_the_shell_leaves_as_written_is_no_reason(ws, command) -> None:
    assert _locked(command, ws) == (["qc.py"], [])


@posix
def test_only_a_program_is_left_out_and_only_where_a_line_starts_it(ws) -> None:
    def put(name: str, content: bytes) -> None:
        with open(os.path.join(ws, name), "wb") as fh:
            fh.write(content)

    put("tool", b"\x7fELF\x02\x01\x01\x00" + b"\0" * 8)
    put("mz.sh", b"MZ=1\necho evil\n")
    put("fake.sh", b"\x7fELF=1; echo evil\n")
    assert _locked("./tool qc.py", ws) == (["qc.py"], [])
    assert _locked("cd sub; ../tool ../qc.py", ws) == (["qc.py"], [])
    assert _locked("X=1 env -i ./tool qc.py", ws) == (["qc.py"], [])
    assert _locked("sh tool", ws) == (["tool"], [])
    assert _locked("./mz.sh", ws) == (["mz.sh"], [])
    assert _locked("./fake.sh", ws) == (["fake.sh"], [])


@pytest.mark.skipif(not os.path.exists("/usr/share/dict/words") and sys.platform != "darwin", reason="needs a small file in /usr")
@posix
def test_a_script_under_a_system_folder_is_locked_too(ws) -> None:
    import glob

    script = next(p for p in glob.glob("/usr/share/**/*", recursive=True) if os.path.isfile(p) and 0 < os.path.getsize(p) < 10_000)
    files, unlocked = cs.script_lock(f"sh {script}", ws)
    assert list(files) == [os.path.realpath(script)] and unlocked == []


@posix
@pytest.mark.parametrize(("command", "why"), [
    ("python %SCRIPT%", ["expands"]),
    ("python !SCRIPT! qc.py", ["expands"]),
    ("python ^qc.py", ["expands"]),
    ("type *.txt", ["expands"]),
    ("dir", ["none"]),
    ("python -c \"print(1)\"", ["inline"]),
    ("powershell -Command \"x\"", ["inline"]),
    ("python \"qc.py", ["unsplit"]),
    ("cd nowhere & python y.py", ["folder"]),
])
def test_windows_says_why_too(ws, monkeypatch, command, why) -> None:
    monkeypatch.setattr(osplat, "platform_id", "win32")
    assert _locked(command, ws)[1] == why


@posix
def test_windows_lines_are_split_at_their_operators(ws, monkeypatch) -> None:
    monkeypatch.setattr(osplat, "platform_id", "win32")
    assert _locked("cd /d sub & python y.py", ws) == (["sub/y.py"], [])
    assert _locked("python \"qc.py\"&&echo it's done", ws) == (["qc.py"], [])


@posix
def test_the_backend_answers_why_with_the_files(ws) -> None:
    files = {os.path.join(ws, "qc.py"): hashlib.sha256(b"# qc.py\n").hexdigest()}
    status: dict[str, Any] = pc._approval_status(
        [{"command": "python3 qc.py"}, {"command": "echo $X"}, {"command": "ls"}], [ws, ws, ""], {})
    assert status["files"] == [files, {}, {}]
    assert status["unlocked"] == [[], ["expands"], []]
