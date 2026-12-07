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
    while the caller's list has too little room, as the real call does."""

    def __init__(self, members: list[int]) -> None:
        self.members = members
        self.calls: list[int] = []

    def QueryInformationJobObject(self, job, cls, ref, size, retlen) -> bool:  # noqa: N802
        buf = ref._obj
        room = len(buf.ProcessIdList)
        self.calls.append(room)
        assert cls == _windows.JobObjectBasicProcessIdList
        buf.NumberOfAssignedProcesses = len(self.members)
        if room < len(self.members):
            return False
        buf.NumberOfProcessIdsInList = len(self.members)
        for i, pid in enumerate(self.members):
            buf.ProcessIdList[i] = pid
        return True


@pytest.fixture()
def kernel(monkeypatch: pytest.MonkeyPatch):
    def install(members: list[int]) -> FakeKernel32:
        fake = FakeKernel32(members)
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
