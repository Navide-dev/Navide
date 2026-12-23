"""reclaim_guard reads a Windows pane's Job Object members
(QueryInformationJobObject, JobObjectBasicProcessIdList) to see work the ppid
walk cannot reach (0-2-54_155c0b n17 ①). kernel32 is stubbed, so this runs on
any host; the real call is verified on the Windows VM."""
from __future__ import annotations

import ctypes

import pytest

from agent_team_backend.osplat import _windows


class FakeKernel32:
    """QueryInformationJobObject over ``members``; fails with ERROR_MORE_DATA
    while the caller's list has too little room, as the real call does.
    ``short`` answers that many times with fewer ids than assigned (a process
    joined between the count and the copy)."""

    def __init__(self, members: list[int], short: int = 0) -> None:
        self.members = members
        self.short = short
        self.calls: list[int] = []
        self.locked: list[bool] = []

    def QueryInformationJobObject(self, job, cls, ref, size, retlen) -> bool:  # noqa: N802
        buf = ref._obj
        room = len(buf.ProcessIdList)
        self.calls.append(room)
        self.locked.append(_windows._jobs_lock.locked())
        assert cls == _windows.JobObjectBasicProcessIdList
        buf.NumberOfAssignedProcesses = len(self.members)
        if room < len(self.members):
            return False
        listed = self.members[:-1] if self.short > 0 else self.members
        self.short -= 1
        buf.NumberOfProcessIdsInList = len(listed)
        for i, pid in enumerate(listed):
            buf.ProcessIdList[i] = pid
        return True

    def TerminateJobObject(self, job, code) -> bool:  # noqa: N802
        self.locked.append(_windows._jobs_lock.locked())
        return True

    def CloseHandle(self, handle) -> bool:  # noqa: N802
        self.locked.append(_windows._jobs_lock.locked())
        return True


@pytest.fixture()
def kernel(monkeypatch: pytest.MonkeyPatch):
    def install(members: list[int], short: int = 0) -> FakeKernel32:
        fake = FakeKernel32(members, short)
        monkeypatch.setattr(_windows, "_kernel32", lambda: fake)
        monkeypatch.setattr(ctypes, "get_last_error", lambda: _windows.ERROR_MORE_DATA, raising=False)
        return fake
    return install


def test_job_pids_lists_every_member(kernel) -> None:
    kernel([300, 301, 310])
    assert _windows._job_pids(7) == [300, 301, 310]


def test_job_pids_grows_its_list_when_the_job_has_more(kernel) -> None:
    fake = kernel(list(range(1000, 1200)))
    assert _windows._job_pids(7) == list(range(1000, 1200))
    assert len(fake.calls) == 2 and fake.calls[1] >= 200


def test_job_members_reads_only_the_job_made_for_this_pid(kernel, monkeypatch: pytest.MonkeyPatch) -> None:
    kernel([300, 310])
    monkeypatch.setitem(_windows._jobs, 300, (7, "1.5"))
    tree = _windows.WindowsProcessTree()
    monkeypatch.setattr(tree, "start_time", lambda pid: "1.5")
    assert tree.job_members(300) == [300, 310]
    # A pid recycled since the job was made, and a pid with no job: no answer.
    monkeypatch.setattr(tree, "start_time", lambda pid: "9.9")
    assert tree.job_members(300) is None
    assert tree.job_members(301) is None


def test_job_pids_reads_again_when_the_list_came_back_short(kernel) -> None:
    """Review N1: fewer ids than assigned processes means one joined midway."""
    fake = kernel([300, 301, 310], short=1)
    assert _windows._job_pids(7) == [300, 301, 310]
    assert len(fake.calls) == 2


def test_the_job_is_read_and_closed_under_the_jobs_lock(kernel, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review S3: a handle closed and reused between the lookup and the query
    would list another pane's job."""
    fake = kernel([300, 310])
    monkeypatch.setitem(_windows._jobs, 300, (7, "1.5"))
    tree = _windows.WindowsProcessTree()
    monkeypatch.setattr(tree, "start_time", lambda pid: "1.5")
    monkeypatch.setattr(_windows.process_tree, "start_time", lambda pid: "1.5", raising=False)
    assert tree.job_members(300) == [300, 310]
    _windows._release_job(300, 7)
    assert fake.locked == [True, True]


@pytest.mark.parametrize("close", [
    lambda tree: tree.release_contained(300, 7),
    lambda tree: tree.end_contained(300, 7),
    lambda tree: tree.end_contained(300),
], ids=["release_contained", "end_contained-own-job", "end_contained-entry"])
def test_contained_jobs_are_closed_under_the_jobs_lock(kernel, monkeypatch: pytest.MonkeyPatch, close) -> None:
    """Review N3: as `_release_job`, so `job_members` never reads a closed and
    reused handle."""
    fake = kernel([])
    monkeypatch.setitem(_windows._jobs, 300, (7, "1.5"))
    close(_windows.WindowsProcessTree())
    assert fake.locked == [True]
    assert 300 not in _windows._jobs


def test_a_job_is_terminated_under_the_jobs_lock(kernel, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review S8: a handle released and reused for another pane's job between
    the lookup and the call would end that pane's whole tree."""
    fake = kernel([])
    monkeypatch.setitem(_windows._jobs, 300, (7, "1.5"))
    checked: list[bool] = []

    def start_time(pid: int) -> str:
        checked.append(_windows._jobs_lock.locked())
        return "1.5"

    monkeypatch.setattr(_windows.process_tree, "start_time", start_time)
    assert _windows._terminate_job(300) is True
    assert checked == [True] and fake.locked == [True]
