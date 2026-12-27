"""Run one ssh login that may open the interactive password window, and end both together."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time
from ctypes import wintypes

from .ssh_test import _stop_process

CANCELLED = 130
TIMED_OUT = 124


def run_login(
    command: list[str],
    env: dict[str, str],
    input_bytes: bytes | None = None,
    timeout: float = 60,
    cancel_event: threading.Event | None = None,
) -> tuple[int, bytes]:
    """Return the exit code (or CANCELLED, TIMED_OUT) and the output of *command*."""
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        shell=False,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0,
        env=env,
    )
    group = _ProcessGroup(process)
    deadline = time.monotonic() + timeout
    pending = input_bytes
    try:
        while True:
            cancelled = cancel_event is not None and cancel_event.is_set()
            if cancelled or time.monotonic() >= deadline:
                group.stop()
                try:
                    raw, _ = process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    raw = b""
                return (CANCELLED if cancelled else TIMED_OUT), raw or b""
            try:
                raw, _ = process.communicate(pending, timeout=0.2)
                return process.returncode, raw or b""
            except subprocess.TimeoutExpired:
                pending = None
    finally:
        group.close()


class _ProcessGroup:
    """A Windows job holding ssh and everything it starts, so they stop together.

    Ending ssh alone leaves its password window open: MSYS2 starts that window
    in a way taskkill /T cannot follow, and the window keeps ssh's output pipe,
    so reading the output would wait until someone closes it (checked on
    18 Dec 2026).
    """

    def __init__(self, process: subprocess.Popen) -> None:
        self._process = process
        self._job = None
        if not sys.platform.startswith("win"):
            return
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            job = kernel32.CreateJobObjectW(None, None)
            if job and kernel32.AssignProcessToJobObject(job, int(process._handle)):
                self._job = job
            elif job:
                kernel32.CloseHandle(wintypes.HANDLE(job))
        except (OSError, AttributeError, ValueError):
            self._job = None

    def stop(self) -> None:
        if self._job is not None:
            kernel32 = ctypes.windll.kernel32
            kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.TerminateJobObject(self._job, 1)
        _stop_process(self._process)

    def close(self) -> None:
        if self._job is not None:
            ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(self._job))
            self._job = None
