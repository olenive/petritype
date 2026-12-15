"""The processors a Linux control group lets the process use, its CPU quota, so
that a run's default cap in threads (``BodyThreads.available``)
honours a container's limit. Python's own count of processors does not see the
quota; Rust's ``std::thread::available_parallelism`` does, and this reads it the
same way, so that both libraries give one number.

The arithmetic is a function of each file's contents (``group``, ``of_v2``,
``of_v1``, ``v1_mount``), and the walk over the files (``of``) is handed the reading
of a file and the test of a path, so both are tested without a container. Anything
unreadable or malformed sets no limit from where it was read. Nothing is read off
Linux (``of_this_process``).
"""

import os
import re
import sys
from typing import Callable, Optional

# A whole number as Rust reads one into a ``usize``: ASCII digits, after an optional plus.
_WHOLE = re.compile(r"\+?[0-9]+")

# Where a control group of version 2 is mounted, and those of version 1 with the CPU
# controller commonly are (``cgroups(7)``), as Rust's standard library looks for them.
_V2_MOUNT = "/sys/fs/cgroup"
_V1_MOUNTS = ("/sys/fs/cgroup/cpu", "/sys/fs/cgroup/cpu,cpuacct")


class CpuQuota:
    """Functions of the CPU quota of the control group the process is in: how many
    processors' worth of time it may use, rounded down, as Rust's standard library
    works it out. ``None`` is no limit."""

    @staticmethod
    def whole(text: str) -> Optional[int]:
        """``text`` as a whole number, at least 0, or ``None``: ASCII digits after an
        optional plus, nothing else (no sign, space or underscore)."""
        return int(text) if _WHOLE.fullmatch(text) else None

    @staticmethod
    def group(cgroup: str) -> Optional[tuple[int, str]]:
        """The control group the process is in, from ``/proc/self/cgroup``: its
        version, 1 or 2, and its path below the mount, without the leading slash;
        ``None`` when no line names one. A line of version 1 counts only when it lists
        the ``cpu`` controller, and wins over one of version 2, which lists none;
        among several, the last of version 1 or the first of version 2."""
        found: Optional[tuple[int, str]] = None
        for line in cgroup.split("\n"):
            fields = line.split(":", 2)
            if len(fields) < 3:
                continue
            controllers = fields[1]
            if controllers == "":
                version = 2
            elif "cpu" in controllers.split(","):
                version = 1
            else:
                continue
            if found is not None and version == 2:
                continue
            found = (version, fields[2][1:])
        return found

    @staticmethod
    def of_v2(cpu_max: str) -> Optional[int]:
        """The quota a ``cpu.max`` file of version 2 sets: its first line's limit over
        its period, both in microseconds, rounded down; ``None`` for ``max``, a period
        of 0 or anything malformed."""
        first = cpu_max.split("\n", 1)[0].removesuffix("\r")
        parts = first.split(" ")
        if len(parts) < 2:
            return None
        limit, period = CpuQuota.whole(parts[0]), CpuQuota.whole(parts[1])
        if limit is None or not period:
            return None
        return limit // period

    @staticmethod
    def of_v1(quota: str, period: str) -> Optional[int]:
        """The quota version 1 sets in ``cpu.cfs_quota_us`` and ``cpu.cfs_period_us``:
        the one over the other, rounded down; ``None`` for a quota of ``-1``, which is
        none, a period of 0 or anything malformed."""
        limit, every = CpuQuota.whole(quota.strip()), CpuQuota.whole(period.strip())
        if limit is None or not every:
            return None
        return limit // every

    @staticmethod
    def v1_mount(mountinfo: str, group: str) -> Optional[tuple[str, str]]:
        """Where a control group of version 1 with the CPU controller is mounted, from
        ``/proc/self/mountinfo``, and ``group`` below it: the first such mount whose
        root holds ``group``, the root taken off it, so that a container which sees
        its own group mounted where the host's root would be finds it. ``None`` when
        none does; a line too short to read is passed over."""
        wanted = CpuQuota.parts(group)
        for line in mountinfo.split("\n"):
            items = line.strip().split(" ")
            if len(items) < 8:
                continue
            root, mount_point, filesystem, options = items[3], items[4], items[-3], items[-1]
            if filesystem != "cgroup" or "cpu" not in options.split(","):
                continue
            if not root.startswith("/"):
                continue
            held = CpuQuota.parts(root)
            if wanted[:len(held)] != held:
                continue
            return mount_point, "/".join(wanted[len(held):])
        return None

    @staticmethod
    def parts(path: str) -> list[str]:
        """The names along ``path``, as a path's components: no empty one and no ``.``."""
        return [part for part in path.split("/") if part not in ("", ".")]

    @staticmethod
    def walk(
        mount: str, group: str, read_quota: Callable[[str], Optional[int]],
    ) -> Optional[int]:
        """The smallest quota ``read_quota`` finds in the directory of ``group`` below
        ``mount`` and in each above it, ``mount`` included, as a group's quota holds
        every group inside it."""
        names = CpuQuota.parts(group)
        found: Optional[int] = None
        for depth in range(len(names), -1, -1):
            quota = read_quota("/".join([mount, *names[:depth]]))
            if quota is not None and (found is None or quota < found):
                found = quota
        return found

    @staticmethod
    def of(read: Callable[[str], Optional[str]], exists: Callable[[str], bool]) -> Optional[int]:
        """The quota of the control group the process is in, ``read`` giving a file's
        contents (``None`` when it cannot be read) and ``exists`` whether a path
        exists. Version 2: ``cpu.max`` in the group's directory and each above it, the
        group known by its ``cgroup.controllers``. Version 1: ``cpu.cfs_quota_us`` and
        ``cpu.cfs_period_us`` the same way, below the first of the common mounts that
        has the group's directory, else below the mount ``/proc/self/mountinfo``
        gives (``v1_mount``)."""
        cgroup = read("/proc/self/cgroup")
        found = None if cgroup is None else CpuQuota.group(cgroup)
        if found is None:
            return None
        version, group = found
        if version == 2:
            if not exists("/".join([_V2_MOUNT, *CpuQuota.parts(group), "cgroup.controllers"])):
                return None

            def read_v2(directory: str) -> Optional[int]:
                text = read(f"{directory}/cpu.max")
                return None if text is None else CpuQuota.of_v2(text)

            return CpuQuota.walk(_V2_MOUNT, group, read_v2)

        def read_v1(directory: str) -> Optional[int]:
            quota, period = read(f"{directory}/cpu.cfs_quota_us"), read(f"{directory}/cpu.cfs_period_us")
            return None if quota is None or period is None else CpuQuota.of_v1(quota, period)

        for mount in _V1_MOUNTS:
            if exists("/".join([mount, *CpuQuota.parts(group)])):
                return CpuQuota.walk(mount, group, read_v1)
        mountinfo = read("/proc/self/mountinfo")
        mounted = None if mountinfo is None else CpuQuota.v1_mount(mountinfo, group)
        if mounted is None:
            return None
        mount, below = mounted
        if not exists("/".join([mount, *CpuQuota.parts(below)])):
            return None
        return CpuQuota.walk(mount, below, read_v1)

    @staticmethod
    def read(path: str) -> Optional[str]:
        """The text of the file at ``path``, or ``None`` when it cannot be read."""
        try:
            with open(path, encoding="utf-8") as file:
                return file.read()
        except (OSError, UnicodeDecodeError):
            return None

    @staticmethod
    def of_this_process() -> Optional[int]:
        """The quota of the control group this process is in, read from the system's
        files on Linux (and Android, as Rust does); ``None`` anywhere else, where
        nothing is read."""
        if not sys.platform.startswith(("linux", "android")):
            return None
        return CpuQuota.of(CpuQuota.read, os.path.exists)
