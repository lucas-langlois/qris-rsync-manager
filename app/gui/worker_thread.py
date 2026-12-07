"""Start a worker object's ``run`` on its QThread."""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QThread


def run_when_started(thread: QThread, worker: QObject) -> None:
    """Call ``worker.run()`` in ``thread`` as soon as the thread starts.

    Always use this instead of ``thread.started.connect(worker.run)``. With
    PySide6 6.12 the plain connection runs ``run`` on the GUI thread when the
    worker's class overrides ``run`` from a parent worker class
    (``SyncUploadWorker``, ``FallbackCommandWorker``), even after
    ``moveToThread``. The window then freezes for the whole transfer and Stop
    does nothing. ``QThread.started`` is emitted from the new thread, so a
    direct connection always runs ``run`` there.
    """
    thread.started.connect(worker.run, Qt.ConnectionType.DirectConnection)
