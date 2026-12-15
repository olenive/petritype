"""The default cap of a run in threads honours a container's limit: on Linux it is
the smaller of the processors Python counts and the CPU
quota of the control group the process is in, at least 1, as Rust's
``std::thread::available_parallelism`` gives it, so a container limited to 2
processors on a host of 16 gives 2 in both libraries. Python's own count does not
see the quota.

The quota is read as Rust's standard library reads it: ``/proc/self/cgroup`` names
the group; version 2's ``cpu.max``, version 1's ``cpu.cfs_quota_us`` over
``cpu.cfs_period_us``, rounded down, in the group's directory and each above it,
the smallest found. Anything unreadable or malformed sets no limit from there, and
nothing is read off Linux. Each case here is a set of files, so none needs a
container."""

import os
import sys
from typing import Callable, Optional

import pytest

from petritype import BodyThreads
from petritype.core.cpu_quota import CpuQuota


def system(files: dict[str, str]) -> tuple[Callable[[str], Optional[str]], Callable[[str], bool]]:
    """The reading of a file and the test of a path, over ``files``: a directory
    exists when a file is in it."""

    def exists(path: str) -> bool:
        return path in files or any(name.startswith(path.rstrip("/") + "/") for name in files)

    return files.get, exists


def quota(files: dict[str, str]) -> Optional[int]:
    return CpuQuota.of(*system(files))


# --- the arithmetic ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, number", [
    ("5", 5), ("+5", 5), ("0", 0), ("200000", 200000),
    ("-1", None), (" 5", None), ("5 ", None), ("5_000", None), ("٣", None), ("", None), ("max", None), ("2.5", None),
])
def test_a_whole_number_is_read_as_rust_reads_one(text, number):
    assert CpuQuota.whole(text) == number


@pytest.mark.parametrize("cpu_max, found", [
    ("200000 100000\n", 2),
    ("150000 100000\n", 1),
    ("50000 100000\n", 0),
    ("200000 100000\r\nignored", 2),
    ("max 100000\n", None),
    ("200000 0\n", None),
    ("200000\n", None),
    ("200000  100000\n", None),
    ("", None),
    ("two one\n", None),
], ids=["2", "1.5 rounded down", "half rounded down", "a second line", "max", "a period of 0", "no period",
        "two spaces", "empty", "words"])
def test_version_2_divides_the_limit_by_the_period(cpu_max, found):
    assert CpuQuota.of_v2(cpu_max) == found


@pytest.mark.parametrize("limit, period, found", [
    ("300000\n", "100000\n", 3),
    ("250000", "100000", 2),
    ("-1\n", "100000\n", None),
    ("300000", "0", None),
    ("", "100000", None),
    ("3e5", "100000", None),
], ids=["3", "2.5 rounded down", "-1, no quota", "a period of 0", "empty", "not whole"])
def test_version_1_divides_the_quota_by_the_period(limit, period, found):
    assert CpuQuota.of_v1(limit, period) == found


@pytest.mark.parametrize("cgroup, found", [
    ("0::/\n", (2, "")),
    ("0::/kubepods/burstable/pod1/c1\n", (2, "kubepods/burstable/pod1/c1")),
    ("12:cpuset:/docker/abc\n4:cpu,cpuacct:/docker/abc\n1:name=systemd:/docker/abc\n", (1, "docker/abc")),
    ("4:cpu,cpuacct:/docker/abc\n0::/user.slice\n", (1, "docker/abc")),
    ("0::/user.slice\n4:cpu,cpuacct:/docker/abc\n", (1, "docker/abc")),
    ("0::/first\n0::/second\n", (2, "first")),
    ("12:cpuset:/docker/abc\n", None),
    ("4:cpuacct,cpu:/docker/abc", (1, "docker/abc")),
    ("4:cpuacct:/docker/abc", None),
    ("", None),
    ("garbage\n", None),
], ids=["version 2 at its root", "version 2 below", "version 1 among others", "version 1 before version 2",
        "version 1 after version 2", "the first of version 2", "no cpu controller", "cpu listed second",
        "cpuacct is not cpu", "empty", "garbage"])
def test_the_group_is_the_one_proc_self_cgroup_names(cgroup, found):
    assert CpuQuota.group(cgroup) == found


MOUNTINFO = (
    "25 30 0:23 / /sys rw,nosuid shared:7 - sysfs sysfs rw\n"
    "33 25 0:28 /docker/abc /sys/fs/cgroup/cpu,cpuacct ro,nosuid master:15 - cgroup cgroup rw,cpu,cpuacct\n"
)


@pytest.mark.parametrize("mountinfo, group, found", [
    (MOUNTINFO, "docker/abc", ("/sys/fs/cgroup/cpu,cpuacct", "")),
    (MOUNTINFO, "docker/abc/inner", ("/sys/fs/cgroup/cpu,cpuacct", "inner")),
    (MOUNTINFO, "docker/abcd", None),
    (MOUNTINFO.replace("rw,cpu,cpuacct", "rw,cpuacct"), "docker/abc", None),
    (MOUNTINFO.replace("- cgroup cgroup", "- cgroup2 cgroup"), "docker/abc", None),
    ("33 25 0:28 / /sys/fs/cgroup/cpu ro - cgroup cgroup rw,cpu\n", "docker/abc", ("/sys/fs/cgroup/cpu", "docker/abc")),
    ("short line\n" + MOUNTINFO, "docker/abc", ("/sys/fs/cgroup/cpu,cpuacct", "")),
], ids=["its own group mounted", "a group inside it", "a name that only starts the same", "no cpu controller",
        "version 2", "the host's root mounted", "a short line passed over"])
def test_a_version_1_mount_is_found_in_mountinfo(mountinfo, group, found):
    assert CpuQuota.v1_mount(mountinfo, group) == found


# --- the files read -----------------------------------------------------------------------------------------


V2_ROOT = {
    "/proc/self/cgroup": "0::/\n",
    "/sys/fs/cgroup/cgroup.controllers": "cpuset cpu io memory pids\n",
    "/sys/fs/cgroup/cpu.max": "200000 100000\n",
}


class TestTheFilesRead:

    def test_a_container_of_version_2_limited_to_2_processors(self):
        assert quota(V2_ROOT) == 2

    def test_version_2_takes_the_smallest_quota_of_the_group_and_those_above_it(self):
        files = {
            "/proc/self/cgroup": "0::/kubepods/pod1/c1\n",
            "/sys/fs/cgroup/kubepods/pod1/c1/cgroup.controllers": "cpu\n",
            "/sys/fs/cgroup/kubepods/pod1/c1/cpu.max": "max 100000\n",
            "/sys/fs/cgroup/kubepods/pod1/cpu.max": "300000 100000\n",
            "/sys/fs/cgroup/kubepods/cpu.max": "800000 100000\n",
            "/sys/fs/cgroup/cpu.max": "not a quota\n",
        }
        assert quota(files) == 3

    def test_version_2_reads_nothing_where_the_group_has_no_directory(self):
        files = {**V2_ROOT, "/proc/self/cgroup": "0::/elsewhere\n"}
        assert quota(files) is None

    def test_version_2_with_no_limit(self):
        assert quota({**V2_ROOT, "/sys/fs/cgroup/cpu.max": "max 100000\n"}) is None

    @pytest.mark.parametrize("mount", ["/sys/fs/cgroup/cpu", "/sys/fs/cgroup/cpu,cpuacct"])
    def test_version_1_under_a_common_mount(self, mount):
        files = {
            "/proc/self/cgroup": "4:cpu,cpuacct:/docker/abc\n",
            f"{mount}/docker/abc/cpu.cfs_quota_us": "-1\n",
            f"{mount}/docker/abc/cpu.cfs_period_us": "100000\n",
            f"{mount}/docker/cpu.cfs_quota_us": "400000\n",
            f"{mount}/docker/cpu.cfs_period_us": "100000\n",
            f"{mount}/cpu.cfs_quota_us": "-1\n",
            f"{mount}/cpu.cfs_period_us": "100000\n",
        }
        assert quota(files) == 4

    def test_version_1_seen_from_inside_a_container_through_mountinfo(self):
        files = {
            "/proc/self/cgroup": "4:cpu,cpuacct:/docker/abc\n",
            "/proc/self/mountinfo": MOUNTINFO,
            "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_quota_us": "200000\n",
            "/sys/fs/cgroup/cpu,cpuacct/cpu.cfs_period_us": "100000\n",
        }
        assert quota(files) == 2

    def test_version_1_with_no_mount_found_sets_no_limit(self):
        files = {"/proc/self/cgroup": "4:cpu,cpuacct:/docker/abc\n", "/proc/self/mountinfo": ""}
        assert quota(files) is None

    @pytest.mark.parametrize("files", [
        {},
        {"/proc/self/cgroup": "garbage"},
        {"/proc/self/cgroup": "0::/\n", "/sys/fs/cgroup/cgroup.controllers": ""},
        {"/proc/self/cgroup": "0::/\n", "/sys/fs/cgroup/cgroup.controllers": "", "/sys/fs/cgroup/cpu.max": "2"},
    ], ids=["nothing readable", "a cgroup file unreadable as one", "no cpu.max", "a malformed cpu.max"])
    def test_anything_unreadable_or_malformed_sets_no_limit(self, files):
        assert quota(files) is None


# --- the default cap ----------------------------------------------------------------------------------------


def counting(monkeypatch, processors: int) -> None:
    """Python counts ``processors`` processors for the process."""
    monkeypatch.setattr(os, "process_cpu_count", lambda: processors, raising=False)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(processors)), raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: processors)


@pytest.mark.reads_the_systems_number
class TestTheDefaultCap:

    @pytest.mark.parametrize("found, cap", [(2, 2), (16, 16), (64, 16), (0, 1), (None, 16)],
                             ids=["a quota of 2", "a quota of all", "a quota above the count", "a quota of 0",
                                  "no quota"])
    def test_it_is_the_smaller_of_the_count_and_the_quota_at_least_1(self, monkeypatch, found, cap):
        counting(monkeypatch, 16)
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(CpuQuota, "of", staticmethod(lambda read, exists: found))
        assert BodyThreads.available() == cap

    def test_a_container_limited_to_2_processors_on_a_host_of_16_gives_2(self, monkeypatch):
        counting(monkeypatch, 16)
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(CpuQuota, "read", staticmethod(lambda path: V2_ROOT.get(path)))
        monkeypatch.setattr(os.path, "exists", lambda path: path in V2_ROOT or path == "/sys/fs/cgroup")
        assert BodyThreads.available() == 2

    @pytest.mark.parametrize("platform", ["darwin", "win32", "emscripten"])
    def test_nothing_is_read_off_linux(self, monkeypatch, platform):
        counting(monkeypatch, 16)
        monkeypatch.setattr(sys, "platform", platform)

        def never(*args):
            raise AssertionError("a file was read off Linux")

        monkeypatch.setattr(CpuQuota, "of", staticmethod(never))
        monkeypatch.setattr(CpuQuota, "read", staticmethod(never))
        assert BodyThreads.available() == 16
