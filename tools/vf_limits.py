"""Serialize and measure local VIDEOFORGE commands on Linux."""
import argparse
from contextlib import contextmanager
import ctypes
import fcntl
import json
import math
import os
from pathlib import Path
import resource
import signal
import subprocess
import time

LOCK = Path(__file__).resolve().parents[1] / "essais/.render.lock"
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")


@contextmanager
def adopt_orphans():
    """Keep descendants visible after their immediate parent exits."""
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    previous = ctypes.c_int()
    if prctl(37, ctypes.byref(previous), 0, 0, 0) != 0:  # PR_GET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Cannot read child subreaper state")
    if prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Cannot adopt orphaned render processes")
    try:
        yield
    finally:
        prctl(36, previous.value, 0, 0, 0)


def process_tree(root, existing_children=()):
    processes = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                processes[int(entry.name)] = (
                    int(fields[1]), int(fields[2]), fields[0],
                    max(0, int(fields[21])) * PAGE_SIZE,
                )
            except (OSError, ValueError, IndexError):
                continue
    supervisor = os.getpid()
    children = {pid for pid, (parent, _, _, _) in processes.items()
                if parent == supervisor}
    if root is None:
        return children
    members = {root} | (children - set(existing_children))
    while True:
        descendants = {pid for pid, (parent, group, _, _) in processes.items()
                       if group == root or parent in members}
        if descendants <= members:
            break
        members.update(descendants)
    for pid in children & members - {root}:
        if processes[pid][2] == "Z":
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
    return {pid: processes[pid][3] for pid in members
            if pid in processes and processes[pid][2] != "Z"}


def execute(command, *, timeout=600, rss_bytes=6 * 1024**3):
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a") as lock, adopt_orphans():
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing_children = process_tree(None)
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        started = time.monotonic()
        peak = 0
        reason = "completed"
        process = None
        code = 127
        try:
            process = subprocess.Popen(
                ["nice", "-n", "10", *command], start_new_session=True,
                env={**os.environ, "HF_HUB_OFFLINE": "1", "VIDEOFORGE_LIMITED_RUN": "1"},
                pass_fds=(lock.fileno(),),
            )
            while True:
                members = process_tree(process.pid, existing_children)
                current = sum(members.values())
                peak = max(peak, current)
                if current > rss_bytes:
                    reason = "rss_limit"
                    break
                if time.monotonic() - started >= timeout:
                    reason = "timeout"
                    break
                if process.poll() is not None and not (members.keys() - {process.pid}):
                    break
                time.sleep(0.03)
        except OSError:
            if process is not None:
                raise
            reason = "spawn_error"
        except KeyboardInterrupt:
            reason = "interrupted"
        finally:
            if process is not None:
                if reason != "completed":
                    # Descendants may start a separate process group. Re-scan
                    # after signalling so newly adopted children are covered.
                    while members := process_tree(process.pid, existing_children):
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        for pid in members.keys() - {process.pid}:
                            try:
                                fd = os.pidfd_open(pid)
                                try:
                                    signal.pidfd_send_signal(fd, signal.SIGKILL)
                                finally:
                                    os.close(fd)
                            except ProcessLookupError:
                                pass
                        time.sleep(0.01)
                    process_tree(process.pid, existing_children)
                code = process.wait()
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        return dict(wall_seconds=time.monotonic() - started,
                    child_cpu_seconds=(after.ru_utime - before.ru_utime +
                                       after.ru_stime - before.ru_stime),
                    peak_rss_bytes=peak, exit_code=code, stop_reason=reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--rss-bytes", type=int, default=6 * 1024**3)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command or not math.isfinite(args.timeout) or min(args.timeout, args.rss_bytes) <= 0:
        parser.error("command and positive limits required")
    metrics = execute(command, timeout=args.timeout, rss_bytes=args.rss_bytes)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(metrics, indent=2) + "\n")
    return {"timeout": 124, "rss_limit": 137, "interrupted": 130}.get(
        metrics["stop_reason"], metrics["exit_code"] % 256)


if __name__ == "__main__":
    raise SystemExit(main())
