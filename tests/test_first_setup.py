from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.core import first_setup
from app.core.first_setup import (
    REGISTERED_MARKER,
    SetupTools,
    build_keygen_command,
    build_register_key_command,
    connect_key,
    create_key,
    key_state,
    next_free_key_path,
    passphrase_opens_key,
    passphrase_problem,
    read_public_key,
)
from app.core.paths import windows_path_to_msys
from app.core.profiles import Profile
from app.core.ssh_test import CommandResult

MSYS_BIN = Path(r"C:\msys64\usr\bin")
KEYGEN = MSYS_BIN / "ssh-keygen.exe"
SH = MSYS_BIN / "sh.exe"
PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeFakeFakeFakeFakeFakeFakeFakeFakeFakeFake uqabcdef"
SSH = r"C:\msys64\usr\bin\ssh.exe"


def _profile(tmp_path: Path, username: str = "uqabcdef", host: str = "ssh1.qriscloud.org.au") -> Profile:
    return Profile(name="Q0101", username=username, host=host, ssh_key_path=str(tmp_path / "key"))


def _key_files(tmp_path: Path) -> None:
    (tmp_path / "key").write_text("PRIVATE KEY CONTENTS", encoding="utf-8")
    (tmp_path / "key.pub").write_text(PUBLIC_KEY + "\n", encoding="utf-8")


def test_tools_report_what_is_missing(tmp_path) -> None:
    present = tmp_path / "tool.exe"
    present.write_text("", encoding="utf-8")
    missing = str(tmp_path / "absent.exe")

    assert SetupTools(str(present), str(present), str(present)).ready
    tools = SetupTools(rsync=missing, ssh=str(present), keygen=missing)
    assert not tools.ready
    assert tools.missing == ["rsync", "ssh-keygen"]


def test_keygen_is_looked_for_beside_ssh() -> None:
    assert first_setup.detect_ssh_keygen(SSH) == r"C:\msys64\usr\bin\ssh-keygen.exe"


def test_key_state_and_passphrase_rules(tmp_path) -> None:
    key = tmp_path / "key"
    assert key_state(key) == "none"
    key.with_name("key.pub").write_text(PUBLIC_KEY, encoding="utf-8")
    assert key_state(key) == "public_only"
    key.write_text("private", encoding="utf-8")
    assert key_state(key) == "ready"
    key.with_name("key.pub").unlink()
    assert key_state(key) == "private_only"

    assert "at least" in passphrase_problem("short", "short")
    assert "not the same" in passphrase_problem("long enough one", "long enough two")
    assert passphrase_problem("long enough one", "long enough one") is None


def test_public_key_reader_refuses_anything_that_is_not_one_public_key(tmp_path) -> None:
    _key_files(tmp_path)
    assert read_public_key(tmp_path / "key") == PUBLIC_KEY

    (tmp_path / "key.pub").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_public_key(tmp_path / "key")
    (tmp_path / "key.pub").write_text(PUBLIC_KEY + "\n" + PUBLIC_KEY + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_public_key(tmp_path / "key")


def test_keygen_command_never_carries_the_passphrase(tmp_path) -> None:
    command = build_keygen_command(tmp_path / "my key", str(KEYGEN), "uqabcdef")

    assert command[:4] == [str(KEYGEN), "-q", "-t", "ed25519"]
    assert command[-2] == "-f"
    assert command[-1] == windows_path_to_msys(tmp_path / "my key")
    assert "-N" not in command


def test_create_key_refuses_to_overwrite(tmp_path, monkeypatch) -> None:
    _key_files(tmp_path)
    monkeypatch.setattr(first_setup, "_run", lambda *_a, **_k: pytest.fail("ssh-keygen must not run"))

    result = create_key(tmp_path / "key", "a long passphrase", str(KEYGEN))

    assert result.returncode != 0
    assert "Nothing was overwritten" in result.output
    assert (tmp_path / "key").read_text(encoding="utf-8") == "PRIVATE KEY CONTENTS"


@pytest.mark.skipif(not KEYGEN.is_file(), reason="needs MSYS2 ssh-keygen")
def test_real_ssh_keygen_creates_a_passphrase_protected_key(tmp_path) -> None:
    key = tmp_path / "folder with space" / "qriscloud_ed25519"

    result = create_key(key, "correct horse battery", str(KEYGEN), "uqabcdef test")

    assert result.returncode == 0, result.output
    assert key_state(key) == "ready"
    assert read_public_key(key).startswith("ssh-ed25519 ")
    assert passphrase_opens_key(key, "correct horse battery", str(KEYGEN))
    assert not passphrase_opens_key(key, "a wrong passphrase", str(KEYGEN))
    assert not passphrase_opens_key(key, "", str(KEYGEN))


@pytest.mark.skipif(not KEYGEN.is_file(), reason="needs MSYS2 ssh-keygen")
def test_real_ssh_keygen_creates_a_key_without_a_passphrase(tmp_path) -> None:
    key = tmp_path / "folder with space" / "qriscloud_ed25519"

    result = create_key(key, "", str(KEYGEN), "uqabcdef test")

    assert result.returncode == 0, result.output
    assert key_state(key) == "ready"
    assert passphrase_opens_key(key, "", str(KEYGEN))


def test_next_free_key_path_skips_names_with_either_file(tmp_path) -> None:
    key = tmp_path / "qriscloud_ed25519"
    key.write_text("PRIVATE", encoding="utf-8")
    (tmp_path / "qriscloud_ed25519_2.pub").write_text(PUBLIC_KEY, encoding="utf-8")

    assert next_free_key_path(key) == tmp_path / "qriscloud_ed25519_3"


def test_an_empty_passphrase_is_allowed_but_a_short_one_is_not() -> None:
    assert passphrase_problem("", "") is None
    assert "at least" in passphrase_problem("short", "short")


def test_register_command_logs_in_by_password_once_and_sends_no_key_file(tmp_path) -> None:
    command = build_register_key_command(_profile(tmp_path), ssh_path=SSH)

    assert command[0] == SSH
    assert "uqabcdef@ssh1.qriscloud.org.au" in command
    assert "NumberOfPasswordPrompts=1" in command
    assert "PubkeyAuthentication=no" in command
    assert "StrictHostKeyChecking=accept-new" in command
    assert "-i" not in command
    assert not any(str(tmp_path) in part for part in command)
    assert command[-1].startswith("sh -c ")
    assert "rm " not in command[-1] and ">> ~/.ssh/authorized_keys" in command[-1]


@pytest.mark.parametrize("username", ["person; rm -rf ~", "user@example.com", "", "two words"])
def test_register_command_rejects_unsafe_usernames(tmp_path, username) -> None:
    with pytest.raises(ValueError):
        build_register_key_command(_profile(tmp_path, username=username), ssh_path=SSH)


def test_register_command_only_targets_qriscloud(tmp_path) -> None:
    with pytest.raises(ValueError):
        build_register_key_command(_profile(tmp_path, host="example.org"), ssh_path=SSH)


def test_register_sends_the_public_key_as_one_unix_line(tmp_path, monkeypatch) -> None:
    seen: dict = {}

    def fake_run(command, env, input_bytes=None, timeout=60, cancel_event=None):
        seen.update(command=command, env=env, input=input_bytes)
        return CommandResult(0, REGISTERED_MARKER)

    monkeypatch.setattr(first_setup, "_run", fake_run)
    monkeypatch.setattr(first_setup, "build_interactive_askpass_environment", lambda *_a, **k: dict(k))

    result = first_setup.run_register_key(_profile(tmp_path), PUBLIC_KEY, ssh_path=SSH)

    assert result.returncode == 0
    assert seen["input"] == PUBLIC_KEY.encode() + b"\n"
    assert seen["env"]["title"] == "QRIScloud login"
    assert "QSAC" in seen["env"]["hint"] and "6 words" in seen["env"]["hint"]
    assert "services.qriscloud.org.au/credential" in seen["env"]["hint"]


@pytest.mark.skipif(not SH.is_file(), reason="needs MSYS2 sh")
def test_register_script_adds_the_key_once_and_keeps_existing_keys(tmp_path) -> None:
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    authorized = home / ".ssh" / "authorized_keys"
    authorized.write_bytes(b"ssh-rsa AAAAexisting someone")  # no final newline
    env = {"HOME": windows_path_to_msys(home), "PATH": str(MSYS_BIN)}

    for _ in range(2):
        done = subprocess.run(
            [str(SH), "-c", first_setup._REGISTER_SCRIPT],
            input=PUBLIC_KEY.encode() + b"\n",
            capture_output=True,
            env=env,
            timeout=60,
        )
        assert done.returncode == 0, done.stderr
        assert REGISTERED_MARKER in done.stdout.decode()

    assert authorized.read_bytes() == b"ssh-rsa AAAAexisting someone\n" + PUBLIC_KEY.encode() + b"\n"


# --- connect_key ---------------------------------------------------------------------


class _Fakes:
    def __init__(self, tests: list[CommandResult], registers: list[CommandResult], opens: bool = True) -> None:
        self.tests, self.registers, self.opens = list(tests), list(registers), opens
        self.calls: list[str] = []
        self.lines: list[str] = []

    def test(self, profile, ssh_path=None, passphrase="", cancel_event=None):
        self.calls.append(f"test {profile.host}")
        return self.tests.pop(0)

    def register(self, profile, public_key, ssh_path=None, cancel_event=None):
        self.calls.append(f"register {profile.host}")
        assert public_key == PUBLIC_KEY
        return self.registers.pop(0)

    def run(self, tmp_path, try_key_first: bool, passphrase: str = "my secret passphrase"):
        return connect_key(
            _profile(tmp_path),
            passphrase,
            SSH,
            try_key_first=try_key_first,
            report=self.lines.append,
            test=self.test,
            register=self.register,
            opens_key=lambda *_args: self.opens,
        )


OK = CommandResult(0, "QRIS_SSH_OK")
DENIED = CommandResult(255, "uqabcdef@ssh1.qriscloud.org.au: Permission denied (publickey,password).")
TIMED_OUT = CommandResult(255, "ssh: connect to host ssh1.qriscloud.org.au port 22: Connection timed out")
REGISTERED = CommandResult(0, REGISTERED_MARKER)


def test_connect_stops_when_an_existing_key_already_works(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([OK], [])

    result = fakes.run(tmp_path, try_key_first=True)

    assert result.ok
    assert fakes.calls == ["test ssh1.qriscloud.org.au"]


def test_connect_registers_a_new_key_then_tests_it(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([OK], [REGISTERED])

    result = fakes.run(tmp_path, try_key_first=False)

    assert result.ok
    assert fakes.calls == ["register ssh1.qriscloud.org.au", "test ssh1.qriscloud.org.au"]
    assert not any("my secret passphrase" in line for line in fakes.lines)


def test_connect_registers_an_existing_key_qriscloud_does_not_know(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([DENIED, OK], [REGISTERED])

    assert fakes.run(tmp_path, try_key_first=True).ok
    assert fakes.calls == [
        "test ssh1.qriscloud.org.au",
        "register ssh1.qriscloud.org.au",
        "test ssh1.qriscloud.org.au",
    ]


def test_wrong_passphrase_is_caught_before_any_login(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([], [], opens=False)

    result = fakes.run(tmp_path, try_key_first=True)

    assert not result.ok
    assert "not the passphrase" in result.message
    assert fakes.calls == []


def test_refused_password_is_never_retried_on_the_second_host(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([], [DENIED])

    result = fakes.run(tmp_path, try_key_first=False)

    assert not result.ok
    assert "ten minutes" in result.message
    assert fakes.calls == ["register ssh1.qriscloud.org.au"]


def test_unreachable_host_falls_back_to_the_other_host(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([OK], [TIMED_OUT, REGISTERED])

    assert fakes.run(tmp_path, try_key_first=False).ok
    assert fakes.calls == [
        "register ssh1.qriscloud.org.au",
        "register ssh2.qriscloud.org.au",
        "test ssh1.qriscloud.org.au",
    ]


def test_no_network_is_reported_as_a_connection_problem(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([], [TIMED_OUT, TIMED_OUT])

    result = fakes.run(tmp_path, try_key_first=False)

    assert not result.ok
    assert "Could not reach QRIScloud" in result.message


def test_login_without_the_marker_is_not_counted_as_registered(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([], [CommandResult(0, "Welcome to QRIScloud")])

    assert not fakes.run(tmp_path, try_key_first=False).ok


def test_missing_public_key_is_reported(tmp_path) -> None:
    (tmp_path / "key").write_text("private", encoding="utf-8")
    fakes = _Fakes([], [])

    result = fakes.run(tmp_path, try_key_first=False)

    assert not result.ok
    assert fakes.calls == []


def test_only_known_network_errors_allow_the_second_host(tmp_path) -> None:
    _key_files(tmp_path)
    unclear = CommandResult(255, "kex_exchange_identification: read: Connection reset by peer")
    fakes = _Fakes([], [unclear])

    assert not fakes.run(tmp_path, try_key_first=False).ok
    assert fakes.calls == ["register ssh1.qriscloud.org.au"]


def test_unanswered_password_window_is_not_retried_on_the_second_host(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([], [CommandResult(124, "No answer after 300 seconds.")])

    result = fakes.run(tmp_path, try_key_first=False)

    assert "not answered in time" in result.message
    assert fakes.calls == ["register ssh1.qriscloud.org.au"]


def test_result_says_when_the_key_was_registered_but_the_test_failed(tmp_path) -> None:
    _key_files(tmp_path)
    fakes = _Fakes([DENIED], [REGISTERED])

    result = fakes.run(tmp_path, try_key_first=False)

    assert not result.ok
    assert result.registered


def test_cancel_stops_the_command_and_the_windows_it_opened(tmp_path) -> None:
    """ssh's password window is a separate process that keeps ssh's output
    pipe. Ending ssh alone left it open and froze the wizard on close."""
    import os
    import sys
    import threading
    import time

    grandchild = "import time; time.sleep(60)"
    child = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {grandchild!r}]); time.sleep(60)"
    cancel = threading.Event()
    threading.Timer(1.0, cancel.set).start()
    started = time.monotonic()

    result = first_setup._run([sys.executable, "-c", child], dict(os.environ), timeout=60, cancel_event=cancel)

    assert result.returncode == 130
    assert time.monotonic() - started < 3.5
