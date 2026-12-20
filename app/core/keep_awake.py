"""Stop Windows from sleeping while a transfer runs. No admin rights needed.

It asks for the computer to stay awake, not the screen, so the screen can
still lock. It cannot override an IT idle logoff or a host restart.
"""

from __future__ import annotations

import ctypes
import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def set_keep_awake(on: bool) -> bool:
    """Ask Windows to stay awake (or allow sleep again). Call from the GUI thread.

    The request belongs to the calling thread and lasts until it is turned off
    or the thread ends. Returns False where it is not supported.
    """
    if not sys.platform.startswith("win"):
        return False
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
    return ctypes.windll.kernel32.SetThreadExecutionState(flags) != 0
