"""First-time setup steps the app runs itself: tool check, SSH key, key registration.

The QRIScloud password (the QSAC) is never seen by the app. ssh asks for it through the
interactive askpass window (``build_interactive_askpass_environment``) and the
answer goes straight back to ssh. The key passphrase reaches ssh-keygen through
the same askpass helper as every other connection, never on a command line.
"""

from __future__ import annotations

import ctypes
import re
import shlex
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .askpass import (
    build_askpass_environment,
    build_interactive_askpass_environment,
    scrub_askpass_environment,
)
from .paths import detect_rsync, detect_ssh, is_executable_file, path_for_ssh, ssh_host_key_options
from .profiles import QRISCLOUD_SSH_HOSTS, Profile, fallback_hosts, profile_with_host
from .rsync_command import SSH_KEEPALIVE_OPTIONS
from .ssh_test import CommandResult, _stop_process, run_ssh_test

SETUP_KEY_NAME = "qriscloud_ed25519"
MIN_PASSPHRASE_LENGTH = 8
REGISTERED_MARKER = "QRIS_KEY_REGISTERED"
PASSWORD_WINDOW_TITLE = "QRIScloud login"
# QRIScloud's password is the QSAC, not a university password. Users confused
# it with the key passphrase in the first live run (18 Dec 2026).
QSAC_URL = "https://services.qriscloud.org.au/credential"
PASSWORD_WINDOW_HINT = (
    "Type your QSAC (QRIScloud Services Access Credential): the 6 words from\n"
    "services.qriscloud.org.au/credential\n"
    "This is not your university password and not your key passphrase."
)
_USERNAME = re.compile(r"[A-Za-z0-9._-]+")
_PUBLIC_KEY = re.compile(r"(ssh-|ecdsa-|sk-)[A-Za-z0-9@.-]+ [A-Za-z0-9+/=]+( [^\r\n]*)?")

# Runs on QRIScloud with the public key as the only line on stdin. It adds the
# key once (a second run changes nothing) and never removes existing keys.
_REGISTER_SCRIPT = (
    "umask 077; mkdir -p ~/.ssh && touch ~/.ssh/authorized_keys && IFS= read -r key && "
    '{ grep -qxF -- "$key" ~/.ssh/authorized_keys || '
    '{ [ -z "$(tail -c 1 ~/.ssh/authorized_keys)" ] || echo >> ~/.ssh/authorized_keys; '
    "printf '%s\\n' \"$key\" >> ~/.ssh/authorized_keys; }; } && "
    f"chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys && echo {REGISTERED_MARKER}"
)


def default_key_path() -> Path:
    return Path.home() / ".ssh" / SETUP_KEY_NAME


def detect_ssh_keygen(ssh_path: str | Path | None = None) -> str:
    """ssh-keygen lives beside ssh in MSYS2, Git and Windows OpenSSH."""
    return str(Path(ssh_path or detect_ssh()).with_name("ssh-keygen.exe"))


@dataclass(frozen=True)
class SetupTools:
    rsync: str
    ssh: str
    keygen: str

    @property
    def missing(self) -> list[str]:
        names = (("rsync", self.rsync), ("SSH", self.ssh), ("ssh-keygen", self.keygen))
        return [name for name, path in names if not is_executable_file(path)]

    @property
    def ready(self) -> bool:
        return not self.missing


def detect_setup_tools() -> SetupTools:
    ssh = detect_ssh()
    return SetupTools(rsync=detect_rsync(), ssh=ssh, keygen=detect_ssh_keygen(ssh))


def public_key_path(key_path: str | Path) -> Path:
    key = Path(key_path).expanduser()
    return key.with_name(key.name + ".pub")


def key_state(key_path: str | Path) -> str:
    """"ready" (both files), "none", "private_only" or "public_only"."""
    private = Path(key_path).expanduser().is_file()
    public = public_key_path(key_path).is_file()
    if private and public:
        return "ready"
    if private:
        return "private_only"
    return "public_only" if public else "none"


def next_free_key_path(key_path: str | Path) -> Path:
    """A new key name beside *key_path* (``qriscloud_ed25519_2``...) with neither file existing.

    Used when the existing key cannot be unlocked: the old files are kept, never overwritten.
    """
    key = Path(key_path)
    number = 2
    while key_state(key.with_name(f"{key.name}_{number}")) != "none":
        number += 1
    return key.with_name(f"{key.name}_{number}")


def passphrase_problem(passphrase: str, repeated: str) -> str | None:
    """Check a chosen passphrase. An empty one means no passphrase, which is allowed."""
    if passphrase and len(passphrase) < MIN_PASSPHRASE_LENGTH:
        return f"Choose a passphrase of at least {MIN_PASSPHRASE_LENGTH} characters."
    if passphrase != repeated:
        return "The two passphrases are not the same. Type them again."
    return None


def read_public_key(key_path: str | Path) -> str:
    """The one-line public key. Raises ValueError if the file is not a public key."""
    path = public_key_path(key_path)
    try:
        lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").split("\n") if line.strip()]
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"Could not read the public key {path}: {exc}") from exc
    if len(lines) != 1 or not _PUBLIC_KEY.fullmatch(lines[0]):
        raise ValueError(f"{path} does not look like an SSH public key.")
    return lines[0]


def build_keygen_command(
    key_path: str | Path, keygen_path: str, comment: str = "", no_passphrase: bool = False
) -> list[str]:
    command = [keygen_path, "-q", "-t", "ed25519"]
    if comment:
        command.extend(["-C", comment])
    if no_passphrase:
        # Empty, so nothing secret on the command line. A real passphrase goes through askpass.
        command.extend(["-N", ""])
    return [*command, "-f", path_for_ssh(key_path, keygen_path)]


def create_key(key_path: str | Path, passphrase: str, keygen_path: str, comment: str = "") -> CommandResult:
    """Create a new key pair. Never overwrites: refuses if either file exists.

    An empty *passphrase* creates a key without one (the default in setup): the
    key file is in the user's Windows profile, so their Windows login protects it.
    """
    key = Path(key_path).expanduser()
    if key_state(key) != "none":
        return CommandResult(1, f"A key file already exists at {key}. Nothing was overwritten.")
    if passphrase and len(passphrase) < MIN_PASSPHRASE_LENGTH:
        return CommandResult(1, f"Choose a passphrase of at least {MIN_PASSPHRASE_LENGTH} characters.")
    env: dict[str, str] | None = None
    try:
        key.parent.mkdir(parents=True, exist_ok=True)
        env = build_askpass_environment(passphrase, ssh_path=keygen_path)
        command = build_keygen_command(key, keygen_path, comment, no_passphrase=not passphrase)
        result = _run(command, env, timeout=60)
    except OSError as exc:
        return CommandResult(1, f"Could not create the key: {exc}")
    finally:
        if env is not None:
            scrub_askpass_environment(env)
    if result.returncode == 0 and key_state(key) != "ready":
        return CommandResult(1, f"ssh-keygen finished but {key} was not created.\n{result.output}")
    return result


def passphrase_opens_key(key_path: str | Path, passphrase: str, keygen_path: str) -> bool:
    """Check a passphrase on this computer, without contacting QRIScloud."""
    env: dict[str, str] | None = None
    try:
        env = build_askpass_environment(passphrase, ssh_path=keygen_path)
        command = [keygen_path, "-y", "-f", path_for_ssh(Path(key_path).expanduser(), keygen_path)]
        return _run(command, env, timeout=60).returncode == 0
    except OSError:
        return False
    finally:
        if env is not None:
            scrub_askpass_environment(env)


def build_register_key_command(profile: Profile, ssh_path: str | None = None) -> list[str]:
    """ssh command that logs in with the QRIScloud password (QSAC) and adds the key from stdin."""
    clean = profile.normalized()
    if not _USERNAME.fullmatch(clean.username):
        raise ValueError("Enter only your QRIScloud username, without spaces or @ symbols.")
    if clean.host not in QRISCLOUD_SSH_HOSTS:
        raise ValueError(f"Keys are only registered on QRIScloud hosts, not {clean.host}.")
    executable = ssh_path or detect_ssh()
    return [
        executable,
        "-T",
        "-p",
        str(clean.ssh_port),
        *SSH_KEEPALIVE_OPTIONS,
        *ssh_host_key_options(executable),
        "-o",
        "ConnectTimeout=15",
        "-o",
        "ConnectionAttempts=1",
        # One try only: repeated wrong passwords lock the account out for ten minutes.
        "-o",
        "NumberOfPasswordPrompts=1",
        "-o",
        "PubkeyAuthentication=no",
        "-o",
        "PreferredAuthentications=password,keyboard-interactive",
        f"{clean.username}@{clean.host}",
        f"sh -c {shlex.quote(_REGISTER_SCRIPT)}",
    ]


def run_register_key(
    profile: Profile,
    public_key: str,
    ssh_path: str | None = None,
    timeout: int = 300,
    cancel_event: threading.Event | None = None,
) -> CommandResult:
    """Register *public_key* on one host. The password is typed into the askpass window."""
    try:
        command = build_register_key_command(profile, ssh_path=ssh_path)
        env = build_interactive_askpass_environment(command[0], title=PASSWORD_WINDOW_TITLE, hint=PASSWORD_WINDOW_HINT)
        # Bytes with a Unix line ending: a text-mode pipe on Windows would add \r.
        return _run(command, env, input_bytes=public_key.encode("utf-8") + b"\n", timeout=timeout, cancel_event=cancel_event)
    except ValueError as exc:
        return CommandResult(1, str(exc))
    except OSError as exc:
        return CommandResult(1, f"Could not start ssh: {exc}")


def _run(
    command: list[str],
    env: dict[str, str],
    input_bytes: bytes | None = None,
    timeout: int = 60,
    cancel_event: threading.Event | None = None,
) -> CommandResult:
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        shell=False,
        creationflags=creationflags,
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
                text = _clean_output(raw)
                if cancelled:
                    return CommandResult(130, text or "Cancelled.")
                return CommandResult(124, f"No answer after {timeout} seconds.\n{text}".strip())
            try:
                raw, _ = process.communicate(pending, timeout=0.2)
                return CommandResult(process.returncode, _clean_output(raw))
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


def _clean_output(raw: bytes | None) -> str:
    text = (raw or b"").decode("utf-8", errors="replace")
    # Drop ssh's "**" post-quantum notices: they are not about this login.
    return "\n".join(line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("**"))


@dataclass(frozen=True)
class ConnectResult:
    ok: bool
    message: str
    registered: bool = False  # the key was added to QRIScloud in this attempt


LOCKOUT_ADVICE = "Wait ten minutes before trying again: repeated failed logins lock the account for a while."


_NETWORK_ERRORS = (
    "connection timed out",
    "operation timed out",
    "could not resolve hostname",
    "connection refused",
    "no route to host",
    "network is unreachable",
    "ssh test timed out",
)


def _connection_failed(result: CommandResult) -> bool:
    """True only for a known network error, when no login was attempted.

    Only then is the other host tried. Anything unclear counts as a login
    attempt, so a second password prompt can never follow a refused one.
    """
    lowered = result.output.lower()
    return (
        result.returncode != 0
        and "permission denied" not in lowered
        and any(error in lowered for error in _NETWORK_ERRORS)
    )


def connect_key(
    profile: Profile,
    passphrase: str,
    ssh_path: str,
    *,
    try_key_first: bool,
    report: Callable[[str], None],
    cancel_event: threading.Event | None = None,
    test: Callable[..., CommandResult] = run_ssh_test,
    register: Callable[..., CommandResult] = run_register_key,
    opens_key: Callable[[str, str, str], bool] = passphrase_opens_key,
) -> ConnectResult:
    """Make the profile's key work on QRIScloud: test it, register it if needed, test again."""

    def cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    def test_key() -> CommandResult:
        result = CommandResult(1, "")
        for host in fallback_hosts(profile):
            report(f"Testing the key on {host}...")
            result = test(profile_with_host(profile, host), ssh_path=ssh_path, passphrase=passphrase, cancel_event=cancel_event)
            if result.returncode == 0 or cancelled() or not _connection_failed(result):
                break
            report(f"{host} did not answer.")
        return result

    if try_key_first:
        # An existing key: check the typed passphrase here first, so a typo
        # never costs a failed login on QRIScloud.
        if not opens_key(profile.ssh_key_path, passphrase, detect_ssh_keygen(ssh_path)):
            return ConnectResult(False, "That is not the passphrase of this key. Check it and try again.")
        result = test_key()
        if cancelled():
            return ConnectResult(False, "Cancelled.")
        if result.returncode == 0:
            return ConnectResult(True, "Your key already works on QRIScloud. Nothing else to do.")
        if _connection_failed(result):
            return ConnectResult(False, _network_message(result))
        report("QRIScloud does not know this key yet.")

    try:
        public_key = read_public_key(profile.ssh_key_path)
    except ValueError as exc:
        return ConnectResult(False, str(exc))

    registered = CommandResult(1, "")
    for host in fallback_hosts(profile):
        report(f"Logging in to {host}. Type your QSAC (6 words) in the window that opens...")
        registered = register(profile_with_host(profile, host), public_key, ssh_path=ssh_path, cancel_event=cancel_event)
        if cancelled():
            return ConnectResult(False, "Cancelled.")
        # Never try the second host after a refused password: that is a second failed login.
        if registered.returncode == 0 or not _connection_failed(registered):
            break
        report(f"{host} did not answer.")
    if registered.returncode != 0 or REGISTERED_MARKER not in registered.output:
        if _connection_failed(registered):
            return ConnectResult(False, _network_message(registered))
        if registered.returncode == 124:
            return ConnectResult(False, "The password window was not answered in time. Click the button to try again.")
        return ConnectResult(
            False,
            "QRIScloud did not accept the login, so the key was not registered. Check the username and "
            f"your QSAC (the 6 words from {QSAC_URL}). {LOCKOUT_ADVICE}\n\nssh said:\n{registered.output or '(nothing)'}",
        )
    report("The key is registered.")

    result = test_key()
    if cancelled():
        return ConnectResult(False, "Cancelled.")
    if result.returncode == 0:
        return ConnectResult(True, "Connected. Your key now works on QRIScloud.", registered=True)
    return ConnectResult(
        False,
        "The key was registered, but the test login with it failed. Click the button to test again.\n\n"
        f"ssh said:\n{result.output or '(nothing)'}",
        registered=True,
    )


def _network_message(result: CommandResult) -> str:
    return (
        "Could not reach QRIScloud. Check the internet connection (and VPN, if your network needs one), "
        f"then try again.\n\nssh said:\n{result.output or '(nothing)'}"
    )
