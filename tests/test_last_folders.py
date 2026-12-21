from __future__ import annotations

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from app.core.last_folders import load_last_folders, save_last_folders, start_remote_path
from app.core.profiles import Profile, save_profiles
from app.gui.main_window import MainWindow
from app.gui.remote_browser_dialog import RemoteListWorker


def _window(monkeypatch, tmp_path) -> MainWindow:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    QApplication.instance() or QApplication([])
    return MainWindow()


def test_saved_folders_load_back(tmp_path) -> None:
    path = tmp_path / "last_folders.json"
    folders = {"Q9560 Girringun": {"local": r"L:\RES_MEG\Survey 2024 é", "remote": "/data/Q9560/projects"}}

    save_last_folders(folders, path)

    assert load_last_folders(path) == folders


def test_missing_or_damaged_file_remembers_nothing(tmp_path) -> None:
    damaged = tmp_path / "damaged.json"
    damaged.write_text("{not json", encoding="utf-8")
    wrong_shape = tmp_path / "wrong.json"
    wrong_shape.write_text('{"A": {"local": 5, "remote": "/data/Q1/x"}, "B": "text"}', encoding="utf-8")

    assert load_last_folders(tmp_path / "missing.json") == {}
    assert load_last_folders(damaged) == {}
    assert load_last_folders(wrong_shape) == {"A": {"remote": "/data/Q1/x"}}


def test_start_remote_path_only_reopens_a_folder_in_the_profile_collection() -> None:
    profile = Profile(name="A", collection_id="Q9560", remote_path="/data/Q9560")

    assert start_remote_path({"A": {"remote": "/data/Q9560/projects"}}, profile) == "/data/Q9560/projects"
    assert start_remote_path({"A": {"remote": "/QRISdata/Q9560/x"}}, profile) == "/QRISdata/Q9560/x"
    # The profile was edited to another collection: open the new one.
    assert start_remote_path({"A": {"remote": "/data/Q8940/projects"}}, profile) == "/data/Q9560"
    assert start_remote_path({"A": {"remote": "/home/user"}}, profile) == "/data/Q9560"
    assert start_remote_path({}, profile) == "/data/Q9560"


def test_window_reopens_the_last_folders_of_the_profile(monkeypatch, tmp_path) -> None:
    local = tmp_path / "Survey 2024"
    local.mkdir()
    monkeypatch.setenv("APPDATA", str(tmp_path))
    save_profiles([Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560")])
    save_last_folders({"A": {"local": str(local), "remote": "/data/Q9560/projects"}})

    window = _window(monkeypatch, tmp_path)

    assert window.local_folder_edit.text() == str(local)
    assert window.remote_path_edit.text() == "/data/Q9560/projects"


def test_window_saves_the_open_folders_when_closed(monkeypatch, tmp_path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("APPDATA", str(tmp_path))
    save_profiles([Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560")])
    window = _window(monkeypatch, tmp_path)

    window._set_local_root(str(other))
    window._apply_remote_entries([], "/data/Q9560/raw/")
    window.closeEvent(QCloseEvent())

    assert load_last_folders() == {"A": {"local": str(other), "remote": "/data/Q9560/raw"}}


def test_window_ignores_a_remembered_local_folder_that_is_gone(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    save_profiles([Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560")])
    save_last_folders({"A": {"local": str(tmp_path / "deleted")}})

    window = _window(monkeypatch, tmp_path)

    assert window.local_folder_edit.text() != str(tmp_path / "deleted")


def test_remote_folder_opens_on_start_only_when_the_profile_can_log_in(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    monkeypatch.setattr("app.gui.main_window.is_executable_file", lambda _path: True)
    calls: list[bool] = []
    monkeypatch.setattr(window, "_refresh_remote_table", lambda force=False: calls.append(force))
    monkeypatch.setattr(window, "_show_errors", lambda errors: calls.append("error popup"))

    window.open_remote_folder_on_start()  # The placeholder profile has no username.
    assert calls == []

    window.profiles = [Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560")]
    window._load_profile_combo("A")
    window.open_remote_folder_on_start()
    assert calls == [True]


def test_setup_banner_names_the_problem_and_fix_opens_the_right_window(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    opened: list[str] = []
    monkeypatch.setattr(window, "_open_setup_guide", lambda: opened.append("setup"))
    monkeypatch.setattr(window, "_edit_profile", lambda: opened.append("edit"))
    monkeypatch.setattr("app.gui.main_window.is_executable_file", lambda _path: True)

    window._update_status()  # A new user's placeholder profile.
    assert not window.setup_banner.isHidden()
    assert "username" in window.setup_banner_label.text()
    window.setup_fix_button.click()

    window.profiles = [
        Profile(name="A", username="", collection_id="Q9560", remote_path="/data/Q9560", ssh_key_path=r"C:\k"),
        Profile(name="B", username="me", collection_id="Q8940", remote_path="/data/Q8940"),
    ]
    window._load_profile_combo("A")
    window.setup_fix_button.click()

    window._load_profile_combo("B")
    assert window.setup_banner.isHidden()
    assert opened == ["setup", "edit"]


def test_setup_banner_reports_missing_tools_first(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    opened: list[str] = []
    monkeypatch.setattr(window, "_open_setup_guide", lambda: opened.append("setup"))
    window.profiles = [Profile(name="B", username="me", collection_id="Q8940", remote_path="/data/Q8940")]
    monkeypatch.setattr("app.gui.main_window.is_executable_file", lambda path: "rsync" not in str(path).lower())
    window._load_profile_combo("B")

    assert window.setup_banner_label.text().startswith("rsync was not found")
    window.setup_fix_button.click()
    assert opened == ["setup"]


def test_places_menu_lists_common_folders_and_drives(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    menu = window.places_button.menu()

    menu.aboutToShow.emit()
    labels = [action.text() for action in menu.actions() if not action.isSeparator()]

    assert labels[:6] == ["Add this folder to favourites", "Recent folders", "Home", "Desktop", "Documents", "Downloads"]
    assert any(label.endswith(":\\") for label in labels[6:])
    menu.aboutToShow.emit()  # Refilled, not appended.
    assert len([action for action in menu.actions() if not action.isSeparator()]) == len(labels)


def test_remote_folder_does_not_open_on_start_without_ssh(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window.profiles = [Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560")]
    window._load_profile_combo("A")
    monkeypatch.setattr("app.gui.main_window.is_executable_file", lambda _path: False)
    calls: list[bool] = []
    monkeypatch.setattr(window, "_refresh_remote_table", lambda force=False: calls.append(force))

    window.open_remote_folder_on_start()

    assert calls == []


def test_failed_listing_at_start_shows_no_dialog_but_a_later_load_does(monkeypatch, tmp_path) -> None:
    window = _window(monkeypatch, tmp_path)
    window.profiles = [Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560")]
    window._load_profile_combo("A")
    monkeypatch.setattr("app.gui.main_window.is_executable_file", lambda _path: True)
    monkeypatch.setattr(window, "_get_session_passphrase", lambda *_args: "")
    started: list[RemoteListWorker] = []

    def start_without_running(thread, worker) -> None:
        started.append(worker)

    monkeypatch.setattr("app.gui.main_window.run_when_started", start_without_running)
    monkeypatch.setattr("app.gui.main_window.QThread.start", lambda _thread: None)
    dialogs: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: dialogs.append(args[1]))

    window.open_remote_folder_on_start()
    started[-1].finished.emit([], "ssh1.qriscloud.org.au: Connection timed out")

    assert dialogs == []
    assert "Click Load" in window.remote_status_label.text()
    assert "Connection timed out" in window.log_output.toPlainText()

    window.remote_thread = None
    window._refresh_remote_table(force=True)
    started[-1].finished.emit([], "ssh1.qriscloud.org.au: Connection timed out")

    assert dialogs == ["Remote listing failed"]


def test_listing_stops_after_the_first_host_rejects_the_key(monkeypatch) -> None:
    commands: list[list[str]] = []

    class FakeProcess:
        returncode = 255

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            return b"me@ssh1.qriscloud.org.au: Permission denied (publickey).\n", None

    def fake_popen(command, **_kwargs):
        commands.append(command)
        return FakeProcess()

    monkeypatch.setattr("app.gui.remote_browser_dialog.subprocess.Popen", fake_popen)
    worker = RemoteListWorker(["ssh"], "", attempts=[("ssh1", ["ssh", "one"]), ("ssh2", ["ssh", "two"])])
    results: list = []
    worker.finished.connect(lambda entries, error: results.append(error))

    worker.run()

    assert commands == [["ssh", "one"]]
    assert "Permission denied" in results[0]


def test_listing_tries_the_other_host_after_a_network_error(monkeypatch) -> None:
    commands: list[list[str]] = []

    class FakeProcess:
        def __init__(self, command) -> None:
            self.returncode = 255 if command[-1] == "one" else 0

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            if self.returncode:
                return b"ssh: connect to host ssh1.qriscloud.org.au port 22: Connection timed out\n", None
            return b"d\traw\t0\t2026-05-25 08:01\t/data/Q9560/raw\n", None

    def fake_popen(command, **_kwargs):
        commands.append(command)
        return FakeProcess(command)

    monkeypatch.setattr("app.gui.remote_browser_dialog.subprocess.Popen", fake_popen)
    worker = RemoteListWorker(["ssh"], "", attempts=[("ssh1", ["ssh", "one"]), ("ssh2", ["ssh", "two"])])
    results: list = []
    worker.finished.connect(lambda entries, error: results.append((entries, error)))

    worker.run()

    assert len(commands) == 2
    assert [entry.name for entry in results[0][0]] == ["raw"]


def test_folders_of_deleted_profiles_are_not_saved(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    save_profiles([Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560")])
    save_last_folders({"A": {"remote": "/data/Q9560/x"}, "Deleted": {"remote": "/data/Q1/y"}})
    window = _window(monkeypatch, tmp_path)

    window.closeEvent(QCloseEvent())

    assert set(load_last_folders()) == {"A"}


def _key_profile_window(monkeypatch, tmp_path, opens):
    """A window whose profile has a key file; *opens* decides which passphrases unlock it."""
    key = tmp_path / "key"
    key.write_text("PRIVATE", encoding="utf-8")
    window = _window(monkeypatch, tmp_path)
    window.profiles = [
        Profile(name="A", username="me", collection_id="Q9560", remote_path="/data/Q9560", ssh_key_path=str(key))
    ]
    window._load_profile_combo("A")
    monkeypatch.setattr("app.gui.main_window.is_executable_file", lambda _path: True)
    monkeypatch.setattr("app.gui.main_window.passphrase_opens_key", lambda _key, passphrase, _keygen: opens(passphrase))
    asked: list[str] = []
    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args[2]))
    return window, asked, warnings


def test_a_key_without_a_passphrase_is_never_asked_for_one(monkeypatch, tmp_path) -> None:
    window, asked, _warnings = _key_profile_window(monkeypatch, tmp_path, opens=lambda passphrase: passphrase == "")
    monkeypatch.setattr(window, "_ask_passphrase", lambda profile: asked.append("asked") or "x")

    assert window._get_session_passphrase(window.current_profile()) == ""
    assert asked == []


def test_a_passphrase_that_does_not_unlock_the_key_never_reaches_qriscloud(monkeypatch, tmp_path) -> None:
    window, _asked, warnings = _key_profile_window(monkeypatch, tmp_path, opens=lambda passphrase: passphrase == "right one")
    answers = iter(["six words typed as the qsac", "right one"])
    monkeypatch.setattr(window, "_ask_passphrase", lambda profile: next(answers))
    profile = window.current_profile()

    assert window._get_session_passphrase(profile) is None
    assert "QSAC" in warnings[0]
    # Not remembered: the next connection asks again.
    assert window._get_session_passphrase(profile) == "right one"
    assert window._get_session_passphrase(profile) == "right one"
    assert len(warnings) == 1


def test_a_blank_answer_for_a_key_with_a_passphrase_is_refused_locally(monkeypatch, tmp_path) -> None:
    window, _asked, warnings = _key_profile_window(monkeypatch, tmp_path, opens=lambda passphrase: passphrase == "right one")
    monkeypatch.setattr(window, "_ask_passphrase", lambda profile: "")

    assert window._get_session_passphrase(window.current_profile()) is None
    assert "Make a new key instead" in warnings[0]
