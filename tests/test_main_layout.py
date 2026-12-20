from __future__ import annotations

from PySide6.QtWidgets import QApplication

from app.core.paths import short_folder_name
from app.core.profiles import Profile
from app.core.remote_dirs import RemoteEntry
from app.gui.main_window import MainWindow, connection_status_html, listing_login_failed


def _window(monkeypatch, tmp_path) -> MainWindow:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    QApplication.instance() or QApplication([])
    return MainWindow()


def test_short_folder_names_for_button_labels() -> None:
    assert short_folder_name("D:\\Fieldwork\\Survey2024", "x") == "Survey2024"
    assert short_folder_name("D:\\", "x") == "D:"
    assert short_folder_name("/data/Q0101/projects/drone/", "x") == "drone"
    assert short_folder_name("", "QRIScloud") == "QRIScloud"
    assert short_folder_name("/", "QRIScloud") == "QRIScloud"
    assert short_folder_name("a" * 40, "x", limit=10) == "a" * 9 + "…"


def test_the_connection_line_follows_the_last_login() -> None:
    profile = Profile(name="p", username="u<b>")
    assert "Not connected yet" in connection_status_html(None, profile)
    assert "Last login to QRIScloud worked, as u&lt;b&gt;" in connection_status_html(True, profile)
    assert "Last login to QRIScloud failed" in connection_status_html(False, profile)
    assert "no QRIScloud username" in connection_status_html(True, Profile(name="p", username=""))


def test_send_and_get_name_both_folders(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    folder = tmp_path / "Survey2024"
    folder.mkdir()
    window.local_folder_edit.setText(str(folder))
    window.remote_path_edit.setText("/data/Q0101/drone")
    assert window.send_sync_button.text() == "Send Survey2024 → drone…"
    assert window.get_sync_button.text() == "Get drone → Survey2024…"
    assert str(folder) in window.send_sync_button.toolTip()
    window.close()


def test_the_tape_note_counts_files_on_tape_in_the_open_folder(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    entries = [
        RemoteEntry("d", "sub", 0, "", "/data/Q0101/s/sub"),
        RemoteEntry("f", "a.tif", 8_000_000, "", "/data/Q0101/s/a.tif", blocks=1),
        RemoteEntry("f", "b.csv", 8_000_000, "", "/data/Q0101/s/b.csv", blocks=16_000),
    ]
    window._apply_remote_entries(entries, "/data/Q0101/s")
    assert not window.remote_tape_label.isHidden()
    assert window.remote_tape_label.text().startswith("1 of 2 files here are on tape")

    window._apply_remote_entries(entries[2:], "/data/Q0101/s")
    assert window.remote_tape_label.isHidden()
    window.close()


def test_a_listing_or_ssh_test_updates_the_connection_line(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window._set_connected(True)
    window._operation_chain_finished("SSH test", 255)
    assert window._connected is False
    window._operation_chain_finished("SSH test", 130)  # Stopped: says nothing about the login.
    assert window._connected is False
    window._operation_chain_finished("SSH test", 0)
    assert window._connected is True
    window._profile_changed()
    assert window._connected is None
    window.close()


def test_only_login_and_network_errors_count_as_a_failed_login() -> None:
    assert listing_login_failed("ssh1.qriscloud.org.au: Permission denied (publickey).")
    assert listing_login_failed("ssh1: ssh: connect to host ssh1 port 22: Connection timed out")
    assert not listing_login_failed("ssh1: remote listing timed out after 60 seconds.")
    assert not listing_login_failed("ssh1: find: '/data/Q0101/nope': No such file or directory")
    assert not listing_login_failed("ssh1: find: '/data/Q0101/x': Permission denied")
