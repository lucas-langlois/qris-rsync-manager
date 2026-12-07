import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QThread

from app.core.profiles import Profile
from app.gui import main_window
from app.gui.worker_thread import run_when_started

PROFILE = Profile(name="test", host="ssh1.example", username="researcher")


def _workers():
    return [
        main_window.FallbackCommandWorker(PROFILE, lambda _: [], "test"),
        main_window.SyncUploadWorker(PROFILE, Path("."), "/data/Q0101", None, None),
        main_window.PackagedUploadWorker(PROFILE, None, "/data/Q0101", dry_run=False),
    ]


@pytest.mark.parametrize("index", range(3), ids=["FallbackCommandWorker", "SyncUploadWorker", "PackagedUploadWorker"])
def test_workers_run_off_the_gui_thread(monkeypatch, tmp_path, index) -> None:
    """With PySide6 6.12 a plain started.connect(worker.run) ran overridden
    run methods (SyncUploadWorker, FallbackCommandWorker) on the GUI thread,
    which froze the window for a whole Synchronise upload."""
    app = QCoreApplication.instance() or QCoreApplication([])
    gui_thread = threading.get_ident()
    ran_on: list[int] = []

    def fake_log_file(_prefix):
        ran_on.append(threading.get_ident())
        return tmp_path / "transfer.log"

    monkeypatch.setattr(main_window, "new_log_file", fake_log_file)
    worker = _workers()[index]
    worker.cancel()  # Every worker stops right after opening its log.
    thread = QThread()
    worker.moveToThread(thread)
    run_when_started(thread, worker)
    worker.finished.connect(thread.quit)
    thread.start()
    for _ in range(500):
        app.processEvents()
        if thread.wait(10):
            break
    assert ran_on, "worker.run never started"
    assert ran_on[0] != gui_thread


def test_threads_are_only_started_through_the_helper() -> None:
    gui = Path(main_window.__file__).parent
    offenders = [
        path.name
        for path in gui.glob("*.py")
        if path.name != "worker_thread.py" and "started.connect(" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
