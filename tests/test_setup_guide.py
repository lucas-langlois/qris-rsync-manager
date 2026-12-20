from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox, QTextEdit

from app.core.first_setup import ConnectResult, SetupTools
from app.core.profiles import Profile, load_profiles
from app.core.ssh_test import CommandResult
from app.gui import setup_guide_dialog
from app.gui.main_window import MainWindow
from app.gui.profile_dialog import ProfileDialog
from app.gui.setup_guide_dialog import (
    MSYS2_INSTALL_COMMANDS,
    PAGE_CONNECT,
    PAGE_DETAILS,
    PAGE_DONE,
    PAGE_KEY,
    PAGE_TOOLS,
    SetupGuideDialog,
)

PUBLIC_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeFakeFakeFakeFakeFakeFakeFakeFakeFakeFake uqabcdef"


def _application() -> QApplication:
    return QApplication.instance() or QApplication([])


def _tools(tmp_path: Path, installed: bool = True) -> SetupTools:
    tool = tmp_path / "tool.exe"
    if installed:
        tool.write_text("", encoding="utf-8")
    return SetupTools(rsync=str(tool), ssh=str(tool), keygen=str(tool))


def _dialog(tmp_path: Path, *, installed: bool = True, key: bool = False) -> SetupGuideDialog:
    """A wizard that never looks at this computer's real tools or ~/.ssh."""
    _application()
    key_path = tmp_path / "ssh" / "qriscloud_ed25519"
    if key:
        key_path.parent.mkdir(exist_ok=True)
        key_path.write_text("PRIVATE", encoding="utf-8")
        key_path.with_name("qriscloud_ed25519.pub").write_text(PUBLIC_KEY + "\n", encoding="utf-8")
    dialog = SetupGuideDialog(detect_tools=lambda: _tools(tmp_path, installed), key_path=key_path)
    dialog.show()
    QApplication.processEvents()
    dialog.username_edit.setText("uqabcdef")
    dialog.collection_edit.setText("q8940")
    return dialog


def _wait_for_task(dialog: SetupGuideDialog) -> None:
    deadline = time.monotonic() + 10
    while (dialog._thread is not None or dialog._busy) and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert dialog._thread is None and not dialog._busy


def test_setup_has_one_page_per_step() -> None:
    _application()
    dialog = SetupGuideDialog()

    assert dialog.pageIds() == [PAGE_DETAILS, PAGE_TOOLS, PAGE_KEY, PAGE_CONNECT, PAGE_DONE]
    assert [dialog.page(page_id).title() for page_id in dialog.pageIds()] == [
        "Enter the details you were given",
        "Install the transfer tools",
        "Your SSH key",
        "Connect your key to QRIScloud",
        "Setup finished",
    ]
    dialog.close()


def test_no_page_tells_the_user_to_open_powershell(tmp_path) -> None:
    dialog = _dialog(tmp_path)
    from PySide6.QtWidgets import QLabel

    text = " ".join(label.text() for label in dialog.findChildren(QLabel))
    commands = [editor.toPlainText() for editor in dialog.findChildren(QTextEdit)]

    assert "PowerShell" not in text
    assert commands == [MSYS2_INSTALL_COMMANDS]
    assert "pacman -S --needed rsync openssh" in MSYS2_INSTALL_COMMANDS
    dialog.close()


def test_pages_name_the_qsac_and_keep_it_apart_from_the_key_passphrase(tmp_path) -> None:
    dialog = _dialog(tmp_path)
    from PySide6.QtWidgets import QLabel

    def text(page_id: int) -> str:
        return " ".join(label.text() for label in dialog.page(page_id).findChildren(QLabel))

    for page_id in (PAGE_DETAILS, PAGE_CONNECT):
        assert "QSAC" in text(page_id)
        assert "6 words" in text(page_id)
        assert "https://services.qriscloud.org.au/credential" in text(page_id)
    assert "not your QSAC" in text(PAGE_KEY)
    assert "UQ password" not in " ".join(text(page_id) for page_id in dialog.pageIds())
    dialog.close()


def test_tools_page_is_skipped_when_msys2_is_installed(tmp_path) -> None:
    dialog = _dialog(tmp_path, installed=True)

    dialog.next()

    assert dialog.currentId() == PAGE_KEY
    dialog.close()


def test_tools_page_blocks_until_the_tools_are_found(tmp_path) -> None:
    dialog = _dialog(tmp_path, installed=False)

    dialog.next()

    assert dialog.currentId() == PAGE_TOOLS
    assert "rsync" in dialog.tools_status_label.text()
    assert not dialog.currentPage().isComplete()

    (tmp_path / "tool.exe").write_text("", encoding="utf-8")  # the user installs MSYS2
    dialog._refresh_tools_page()

    assert dialog.currentPage().isComplete()
    assert "Ready" in dialog.tools_status_label.text()
    dialog.next()
    assert dialog.currentId() == PAGE_KEY
    dialog.close()


def test_existing_key_is_reused_and_never_recreated(tmp_path) -> None:
    dialog = _dialog(tmp_path, key=True)

    dialog.next()

    assert dialog.currentId() == PAGE_KEY
    assert dialog.currentPage().isComplete()
    assert not dialog.create_key_box.isVisible()
    assert "found and will be used" in dialog.key_status_label.text()
    dialog.close()


def test_key_is_created_in_the_app_with_a_checked_passphrase(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path)
    dialog.next()
    assert dialog.create_key_box.isVisible()
    assert not dialog.currentPage().isComplete()
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, message, *_a: warnings.append(message))
    created: list[tuple] = []

    def fake_create_key(key_path, passphrase, keygen_path, comment=""):
        created.append((Path(key_path), passphrase))
        Path(key_path).parent.mkdir(exist_ok=True)
        Path(key_path).write_text("PRIVATE", encoding="utf-8")
        Path(str(key_path) + ".pub").write_text(PUBLIC_KEY + "\n", encoding="utf-8")
        return CommandResult(0, "")

    monkeypatch.setattr(setup_guide_dialog, "create_key", fake_create_key)

    dialog.use_passphrase_check.setChecked(True)
    dialog._create_key()
    assert "untick" in warnings[-1]
    dialog.passphrase_edit.setText("a good passphrase")
    dialog.passphrase_again_edit.setText("a different one")
    dialog._create_key()
    assert "not the same" in warnings[-1]
    assert created == []

    dialog.passphrase_again_edit.setText("a good passphrase")
    dialog._create_key()
    _wait_for_task(dialog)

    assert created == [(tmp_path / "ssh" / "qriscloud_ed25519", "a good passphrase")]
    assert dialog.key_created
    assert dialog.currentPage().isComplete()
    assert dialog.passphrase_edit.text() == ""
    dialog.close()


def test_key_is_created_without_a_passphrase_by_default(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path)
    dialog.next()
    assert not dialog.use_passphrase_check.isChecked()
    assert dialog.passphrase_fields.isHidden()
    created: list[tuple] = []

    def fake_create_key(key_path, passphrase, keygen_path, comment=""):
        created.append((Path(key_path), passphrase))
        Path(key_path).parent.mkdir(exist_ok=True)
        Path(key_path).write_text("PRIVATE", encoding="utf-8")
        Path(str(key_path) + ".pub").write_text(PUBLIC_KEY + "\n", encoding="utf-8")
        return CommandResult(0, "")

    monkeypatch.setattr(setup_guide_dialog, "create_key", fake_create_key)
    # Typed and then unticked: the passphrase is dropped, not used.
    dialog.use_passphrase_check.setChecked(True)
    dialog.passphrase_edit.setText("typed then changed my mind")
    dialog.use_passphrase_check.setChecked(False)

    dialog._create_key()
    _wait_for_task(dialog)

    assert created == [(tmp_path / "ssh" / "qriscloud_ed25519", "")]
    assert dialog.key_created
    dialog.close()


def test_a_forgotten_key_can_be_replaced_by_a_new_one_without_touching_it(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path, key=True)
    dialog.next()
    old_key = dialog.key_path
    assert dialog.new_key_button.isVisible()
    assert not dialog.create_key_box.isVisible()

    dialog.new_key_button.click()

    assert dialog.key_path == old_key.with_name("qriscloud_ed25519_2")
    assert dialog.create_key_box.isVisible()
    assert not dialog.new_key_button.isVisible()
    assert old_key.read_text(encoding="utf-8") == "PRIVATE"
    dialog.close()


def test_a_public_key_or_putty_key_is_never_used_as_the_private_key(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path, key=True)
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, message, *_a: warnings.append(message))
    original = dialog.key_path

    dialog.use_key(str(original) + ".pub")
    assert dialog.key_path == original

    dialog.use_key(tmp_path / "ssh" / "old.ppk")
    assert dialog.key_path == original
    assert "PuTTY" in warnings[0]
    dialog.close()


def test_connect_step_runs_in_the_app_and_unlocks_the_last_page(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path, key=True)
    dialog.next()
    dialog.next()
    assert dialog.currentId() == PAGE_CONNECT
    assert not dialog.currentPage().isComplete()
    assert dialog.existing_passphrase_edit.isVisible()
    calls: list[dict] = []

    def fake_connect(profile, passphrase, ssh_path, *, try_key_first, report, cancel_event):
        calls.append({"user": profile.username, "passphrase": passphrase, "try_key_first": try_key_first})
        report("Testing the key on ssh1.qriscloud.org.au...")
        return ConnectResult(True, "Connected. Your key now works on QRIScloud.")

    monkeypatch.setattr(setup_guide_dialog, "connect_key", fake_connect)
    dialog.existing_passphrase_edit.setText("my passphrase")
    dialog._connect()
    _wait_for_task(dialog)

    assert calls == [{"user": "uqabcdef", "passphrase": "my passphrase", "try_key_first": True}]
    assert dialog.connected
    assert dialog.session_passphrase == "my passphrase"
    assert "Testing the key" in dialog.connect_log.toPlainText()
    assert "my passphrase" not in dialog.connect_log.toPlainText()
    assert dialog.currentPage().isComplete()
    assert dialog.existing_passphrase_edit.text() == ""

    dialog.next()
    assert dialog.currentId() == PAGE_DONE
    assert "uqabcdef" in dialog.profile_summary_label.text()
    assert "/data/Q8940" in dialog.profile_summary_label.text()
    assert "Connected" in dialog.profile_summary_label.text()
    dialog.close()


def test_failed_connection_keeps_next_locked_and_offers_help(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path, key=True)
    dialog.next()
    dialog.next()
    monkeypatch.setattr(
        setup_guide_dialog,
        "connect_key",
        lambda *_a, **_k: ConnectResult(False, "QRIScloud did not accept the login <b>"),
    )

    dialog._connect()
    _wait_for_task(dialog)

    assert not dialog.connected
    assert dialog.session_passphrase is None
    assert not dialog.currentPage().isComplete()
    assert "&lt;b&gt;" in dialog.connect_result_label.text()
    assert dialog.connect_help.isVisible()

    dialog.skip_connect_check.setChecked(True)
    assert dialog.currentPage().isComplete()
    dialog.close()


def test_retry_after_registering_tests_the_key_before_asking_for_the_password_again(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path, key=True)
    dialog.key_created = True  # a key made in this wizard is normally registered straight away
    dialog.next()
    dialog.next()
    tried: list[bool] = []

    def fake_connect(*_args, try_key_first, **_kwargs):
        tried.append(try_key_first)
        return ConnectResult(False, "The key was registered, but the test login with it failed.", registered=True)

    monkeypatch.setattr(setup_guide_dialog, "connect_key", fake_connect)
    dialog._connect()
    _wait_for_task(dialog)
    dialog._connect()
    _wait_for_task(dialog)

    assert tried == [False, True]
    dialog.close()


def test_closing_the_wizard_stops_a_running_step(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path, key=True)
    dialog.next()
    dialog.next()
    stopped: list[bool] = []

    def slow_connect(*_args, cancel_event, **_kwargs):
        stopped.append(cancel_event.wait(10))
        return ConnectResult(False, "Cancelled.")

    monkeypatch.setattr(setup_guide_dialog, "connect_key", slow_connect)
    dialog._connect()
    for _ in range(20):
        QApplication.processEvents()

    dialog.reject()

    assert stopped == [True]
    assert dialog._thread is None or not dialog._thread.isRunning()


def test_first_page_validates_uq_username_and_q_number(tmp_path, monkeypatch) -> None:
    dialog = _dialog(tmp_path)
    dialog.username_edit.setText("user@example.com")
    dialog.collection_edit.setText("collection")
    warnings: list[str] = []
    monkeypatch.setattr(
        "app.gui.setup_guide_dialog.QMessageBox.warning",
        lambda _parent, _title, message: warnings.append(message),
    )

    assert not dialog.validateCurrentPage()
    assert "without spaces or @ symbols" in warnings[0]
    assert "Q followed by four digits" in warnings[0]
    dialog.close()


def test_guide_builds_prefilled_profile(tmp_path) -> None:
    dialog = _dialog(tmp_path)

    profile = dialog.profile_template()

    assert profile.username == "uqabcdef"
    assert profile.collection_id == "Q8940"
    assert profile.remote_path == "/data/Q8940"
    assert profile.host == "ssh1.qriscloud.org.au"
    assert Path(profile.ssh_key_path) == tmp_path / "ssh" / "qriscloud_ed25519"
    dialog.close()


def _main_window(monkeypatch, tmp_path) -> MainWindow:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    _application()
    return MainWindow()


def test_new_user_is_offered_setup_and_the_placeholder_profile_is_replaced(monkeypatch, tmp_path) -> None:
    window = _main_window(monkeypatch, tmp_path)
    assert window.needs_first_time_setup()
    loads: list[bool] = []
    monkeypatch.setattr(window, "_refresh_remote_table", lambda force=False: loads.append(force))
    profile = Profile(name="Q8940", username="uqabcdef", collection_id="Q8940", remote_path="/data/Q8940",
                      ssh_key_path=str(tmp_path / "key")).normalized()

    window._save_setup_profile(profile, "my passphrase")

    assert [item.name for item in window.profiles] == ["Q8940"]
    assert [item.username for item in load_profiles()] == ["uqabcdef"]
    assert window.current_profile().name == "Q8940"
    assert not window.needs_first_time_setup()
    assert window._get_session_passphrase(profile) == "my passphrase"
    assert loads == [True]
    window.close()


def test_setup_asks_before_replacing_a_different_profile_of_the_same_name(monkeypatch, tmp_path) -> None:
    window = _main_window(monkeypatch, tmp_path)
    monkeypatch.setattr(window, "_refresh_remote_table", lambda force=False: None)
    first = Profile(name="Q8940", username="uqabcdef", collection_id="Q8940", remote_path="/data/Q8940").normalized()
    window._save_setup_profile(first, None)
    answers = [QMessageBox.No]
    asked: list[str] = []
    monkeypatch.setattr(QMessageBox, "question", lambda _p, _t, message, *_a: asked.append(message) or answers[0])
    other = Profile(name="Q8940", username="s1234567", collection_id="Q8940", remote_path="/data/Q8940").normalized()

    window._save_setup_profile(other, None)

    assert "already exists" in asked[0]
    assert [item.username for item in window.profiles] == ["uqabcdef"]
    window.close()


def test_profile_rejects_public_key_and_explains_fields() -> None:
    _application()
    dialog = ProfileDialog()
    dialog.username_edit.setText("uqabcdef")
    dialog.key_path_edit.setText(r"C:\Users\person\.ssh\qriscloud_ed25519.pub")

    assert any("private key" in error for error in dialog.validation_errors())
    assert "granted access" in dialog.username_edit.toolTip()
    assert "not .pub" in dialog.key_path_edit.placeholderText()
    assert "suggested filename" in dialog.key_path_edit.toolTip()
    dialog.close()


def test_profile_dialog_prefills_suggested_key_only_when_empty(tmp_path) -> None:
    _application()
    key = tmp_path / "qriscloud_ed25519"
    key.write_text("private", encoding="utf-8")

    new_dialog = ProfileDialog(suggested_key_path=str(key))
    assert new_dialog.key_path_edit.text() == str(key)
    assert new_dialog.validation_warnings() == []
    new_dialog.close()

    existing = Profile(name="Q0101", username="alice", ssh_key_path=str(tmp_path / "other_key"))
    edit_dialog = ProfileDialog(existing, suggested_key_path=str(key))
    assert edit_dialog.key_path_edit.text() == str(tmp_path / "other_key")
    assert "not found" in edit_dialog.validation_warnings()[0]
    edit_dialog.close()


def test_profile_dialog_warns_and_can_cancel_save_without_key(monkeypatch) -> None:
    _application()
    dialog = ProfileDialog()
    dialog.username_edit.setText("alice")
    dialog.key_path_edit.setText("")
    asked: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda _parent, _title, message, *_args: asked.append(message) or QMessageBox.No
    )

    dialog._validate_and_accept()

    assert "No SSH key is selected" in asked[0]
    assert dialog.result() != ProfileDialog.Accepted
    dialog.close()
