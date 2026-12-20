from __future__ import annotations

import html
import re
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from app.core.first_setup import (
    LOCKOUT_ADVICE,
    MIN_PASSPHRASE_LENGTH,
    QSAC_URL,
    ConnectResult,
    SetupTools,
    connect_key,
    create_key,
    default_key_path,
    detect_setup_tools,
    key_state,
    next_free_key_path,
    passphrase_problem,
    public_key_path,
    read_public_key,
)
from app.core.profiles import DEFAULT_HOST, Profile
from app.gui.worker_thread import run_when_started


QRIS_COLLECTION_GUIDE_URL = (
    "https://www.qriscloud.org.au/support/qriscloud-documentation/"
    "93-using-qrisdata-collections"
)
QRIS_SUPPORT_URL = "https://qriscloud.zendesk.com/hc/en-us/requests/new"
MSYS2_URL = "https://www.msys2.org/"
MSYS2_FOLDER = r"C:\msys64"
MSYS2_INSTALL_COMMANDS = "pacman -Syu\npacman -S --needed rsync openssh"

PAGE_DETAILS, PAGE_TOOLS, PAGE_KEY, PAGE_CONNECT, PAGE_DONE = range(5)

_GOOD = "color:#16733a"
_WARN = "color:#9a4d00"


def _paragraph(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.RichText)
    label.setOpenExternalLinks(True)
    return label


def _code(text: object) -> str:
    return f"<code>{html.escape(str(text))}</code>"


class _StepPage(QWizardPage):
    """A page whose Next button waits until the step has been done."""

    def __init__(self, is_complete: Callable[[], bool]) -> None:
        super().__init__()
        self._is_complete = is_complete

    def isComplete(self) -> bool:
        return self._is_complete()


class SetupTaskWorker(QObject):
    """Runs one setup step (create the key, connect it) off the GUI thread."""

    progress = Signal(str)
    finished = Signal(object)  # ConnectResult

    def __init__(self, task: Callable[[Callable[[str], None], threading.Event], ConnectResult]) -> None:
        super().__init__()
        self._task = task
        self._cancelled = threading.Event()

    @Slot()
    def run(self) -> None:
        try:
            result = self._task(self.progress.emit, self._cancelled)
        except Exception as exc:  # A setup step must never take the app down.
            result = ConnectResult(False, f"Unexpected problem: {exc}")
        self.finished.emit(result)

    def cancel(self) -> None:
        self._cancelled.set()


class SetupGuideDialog(QWizard):
    """First-time setup: checks the tools, creates and registers the SSH key, builds a profile."""

    def __init__(
        self,
        parent=None,
        *,
        offer_profile_creation: bool = True,
        detect_tools: Callable[[], SetupTools] = detect_setup_tools,
        key_path: str | Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.offer_profile_creation = offer_profile_creation
        self._detect_tools = detect_tools
        self.key_path = Path(key_path) if key_path else default_key_path()
        self.key_created = False
        self.connected = False
        self._passphrase = ""
        self._connected_as: tuple[str, str] | None = None
        self._registered_as: tuple[str, str] | None = None
        self._busy = False
        self._thread: QThread | None = None
        self._worker: SetupTaskWorker | None = None
        self._on_task_done: Callable[[ConnectResult], None] | None = None

        self.setWindowTitle("First-time QRIScloud setup")
        self.setMinimumSize(720, 580)
        self.setWizardStyle(QWizard.ModernStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage)

        self.setPage(PAGE_DETAILS, self._details_page())
        self.setPage(PAGE_TOOLS, self._tools_page())
        self.setPage(PAGE_KEY, self._key_page())
        self.setPage(PAGE_CONNECT, self._connect_page())
        self.setPage(PAGE_DONE, self._done_page())
        self.setButtonText(QWizard.FinishButton, "Save profile" if offer_profile_creation else "Close")
        self.currentIdChanged.connect(self._page_changed)

    # --- Results for the main window ---------------------------------------------------

    @property
    def create_profile_after_finish(self) -> bool:
        return self.offer_profile_creation

    @property
    def session_passphrase(self) -> str | None:
        """The key passphrase, once a connection with it has succeeded. Memory only."""
        return self._passphrase if self.connected else None

    def profile_template(self) -> Profile:
        collection = self.collection_edit.text().strip().upper() or "Q0101"
        return Profile(
            name=collection,
            username=self.username_edit.text().strip(),
            host=DEFAULT_HOST,
            collection_id=collection,
            remote_path=f"/data/{collection}",
            ssh_port=22,
            ssh_key_path=str(self.key_path),
            rsync_path=self._detect_tools().rsync,
        ).normalized()

    # --- Navigation --------------------------------------------------------------------

    def nextId(self) -> int:
        # The tools page only appears when something is missing.
        if self.currentId() == PAGE_DETAILS and self._detect_tools().ready:
            return PAGE_KEY
        return super().nextId()

    def validateCurrentPage(self) -> bool:
        if self.currentId() != PAGE_DETAILS:
            return super().validateCurrentPage()
        username = self.username_edit.text().strip()
        collection = self.collection_edit.text().strip().upper()
        errors: list[str] = []
        if not re.fullmatch(r"[A-Za-z0-9._-]+", username):
            errors.append("Enter only your QRIScloud username, without spaces or @ symbols.")
        if not re.fullmatch(r"Q\d{4}", collection):
            errors.append("Collection ID must be Q followed by four digits, for example Q0101.")
        if errors:
            QMessageBox.warning(self, "Check your details", "\n".join(f"• {error}" for error in errors))
            return False
        self.username_edit.setText(username)
        self.collection_edit.setText(collection)
        return super().validateCurrentPage()

    def _page_changed(self, page_id: int) -> None:
        if page_id == PAGE_TOOLS:
            self._refresh_tools_page()
        elif page_id == PAGE_KEY:
            self._refresh_key_page()
        elif page_id == PAGE_CONNECT:
            self._refresh_connect_page()
        elif page_id == PAGE_DONE:
            self._refresh_done_page()

    def done(self, result: int) -> None:
        worker, thread = self._worker, self._thread
        if worker is not None:
            worker.cancel()
        if thread is not None:
            thread.quit()
            thread.wait(8000)
        self.passphrase_edit.clear()
        self.passphrase_again_edit.clear()
        self.existing_passphrase_edit.clear()
        super().done(result)

    # --- Page 1: details ---------------------------------------------------------------

    def _details_page(self) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("Enter the details you were given")
        page.setSubTitle("This setup assumes your account already has access to the collection.")
        layout = QVBoxLayout(page)
        layout.addWidget(
            _paragraph(
                "<p>This setup connects the app to your QRIScloud collection. It does each step for you; "
                "you only type your details, and your QRIScloud password once.</p>"
                "<p><b>Have your QSAC ready.</b> The QSAC (QRIScloud Services Access Credential) is the "
                "password for QRIScloud: <b>6 words</b>. It is not your university password. "
                f'<a href="{QSAC_URL}">Get your QSAC at services.qriscloud.org.au/credential</a></p>'
                "<p>Use the exact username that was granted access to the collection.</p>"
            )
        )
        layout.addWidget(QLabel("QRIScloud username (the one that goes with your QSAC)"))
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Your QRIScloud username")
        page.registerField("username*", self.username_edit)
        layout.addWidget(self.username_edit)
        layout.addWidget(QLabel("Collection ID (for example Q0101)"))
        self.collection_edit = QLineEdit()
        self.collection_edit.setPlaceholderText("Q0101")
        self.collection_edit.setMaxLength(20)
        page.registerField("collection*", self.collection_edit)
        layout.addWidget(self.collection_edit)
        layout.addWidget(
            _paragraph(
                f'<p><a href="{QRIS_COLLECTION_GUIDE_URL}">Open the official QRISdata collection guide</a></p>'
            )
        )
        layout.addStretch()
        return page

    # --- Page 2: tools (skipped when they are installed) -------------------------------

    def _tools_page(self) -> QWizardPage:
        page = _StepPage(lambda: self._detect_tools().ready)
        page.setTitle("Install the transfer tools")
        page.setSubTitle("The app needs rsync and SSH from MSYS2. They were not found on this computer.")
        layout = QVBoxLayout(page)
        self.tools_status_label = _paragraph("")
        layout.addWidget(self.tools_status_label)
        layout.addWidget(
            _paragraph(
                "<ol><li>Download MSYS2 from its official website and install it in the default "
                f"{_code(MSYS2_FOLDER)} location. On a shared or managed computer, ask IT to do this.</li>"
                "<li>Open <b>MSYS2 MSYS</b> from the Start menu (not UCRT64 or MINGW64).</li>"
                "<li>Paste the first command below and press Enter. If told to close the window, close it, "
                "reopen <b>MSYS2 MSYS</b>, and run the first command again.</li>"
                "<li>Run the second command. Press <b>Y</b> when asked to install the packages.</li>"
                "<li>Come back here and click <b>Check again</b>.</li></ol>"
            )
        )
        website_button = QPushButton("Open the official MSYS2 website")
        website_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(MSYS2_URL)))
        layout.addWidget(website_button)
        layout.addWidget(self._command_box(MSYS2_INSTALL_COMMANDS, "Copy MSYS2 install commands"))
        check_button = QPushButton("Check again")
        check_button.clicked.connect(self._refresh_tools_page)
        layout.addWidget(check_button)
        layout.addStretch()
        self._tools_page_widget = page
        return page

    def _refresh_tools_page(self) -> None:
        tools = self._detect_tools()
        if tools.ready:
            text = f"<p style='{_GOOD}'><b>Ready:</b> rsync and SSH were found. Click Next.</p>"
        else:
            text = (
                f"<p style='{_WARN}'><b>Setup needed:</b> {html.escape(', '.join(tools.missing))} "
                "not found.</p>"
            )
        self.tools_status_label.setText(text)
        self._tools_page_widget.completeChanged.emit()

    # --- Page 3: SSH key ---------------------------------------------------------------

    def _key_page(self) -> QWizardPage:
        page = _StepPage(lambda: not self._busy and key_state(self.key_path) == "ready")
        page.setTitle("Your SSH key")
        page.setSubTitle("The key proves who you are, so the app never needs to save your QRIScloud password.")
        layout = QVBoxLayout(page)
        layout.addWidget(
            _paragraph(
                "<p>An SSH key is a pair of files in your Windows user folder. The <b>private</b> file stays "
                "on this computer and works like a password: never share it. The <b>public</b> file "
                "(ending in <code>.pub</code>) is the part QRIScloud is given.</p>"
            )
        )
        self.key_status_label = _paragraph("")
        layout.addWidget(self.key_status_label)

        self.create_key_box = QWidget()
        box = QVBoxLayout(self.create_key_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(
            _paragraph(
                "<p>The key is saved in your Windows user folder, so your Windows login protects it, "
                "and the app connects without asking for anything.</p>"
            )
        )
        self.use_passphrase_check = QCheckBox("Also protect the key with a passphrase (optional)")
        self.use_passphrase_check.toggled.connect(self._show_passphrase_fields)
        box.addWidget(self.use_passphrase_check)
        self.passphrase_fields = QWidget()
        fields = QVBoxLayout(self.passphrase_fields)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.addWidget(
            _paragraph(
                f"<p>Invent a new passphrase of at least {MIN_PASSPHRASE_LENGTH} characters. "
                "<b>This is not your QSAC</b> and not your university password. The app asks for it once "
                "each time you open it. <b>It cannot be recovered</b>, so keep it in your password "
                "manager.</p>"
            )
        )
        self.passphrase_edit = QLineEdit()
        self.passphrase_edit.setEchoMode(QLineEdit.Password)
        self.passphrase_edit.setPlaceholderText("New passphrase")
        fields.addWidget(self.passphrase_edit)
        self.passphrase_again_edit = QLineEdit()
        self.passphrase_again_edit.setEchoMode(QLineEdit.Password)
        self.passphrase_again_edit.setPlaceholderText("Type it again")
        fields.addWidget(self.passphrase_again_edit)
        self.passphrase_fields.hide()
        box.addWidget(self.passphrase_fields)
        self.create_key_button = QPushButton("Create my key")
        self.create_key_button.clicked.connect(self._create_key)
        box.addWidget(self.create_key_button)
        layout.addWidget(self.create_key_box)

        self.new_key_button = QPushButton("Make a new key instead (for example, I forgot this key's passphrase)")
        self.new_key_button.setToolTip("The existing key files are kept. The new key gets a new file name.")
        self.new_key_button.clicked.connect(lambda: self.use_key(next_free_key_path(self.key_path)))
        layout.addWidget(self.new_key_button)

        self.other_key_button = QPushButton("Use a key I already have…")
        self.other_key_button.setToolTip("Pick the private key file (the one without .pub).")
        self.other_key_button.clicked.connect(self._choose_other_key)
        layout.addWidget(self.other_key_button)
        layout.addStretch()
        self._key_page_widget = page
        return page

    def _refresh_key_page(self) -> None:
        state = key_state(self.key_path)
        path = _code(self.key_path)
        if state == "ready":
            found = "Your key was created" if self.key_created else "A key was found and will be used"
            text = f"<p style='{_GOOD}'><b>Ready:</b> {found}: {path}. Click Next.</p>"
        elif state == "none":
            text = f"<p>You do not have a QRIScloud key yet. It will be created as {path}.</p>"
        elif state == "private_only":
            text = (
                f"<p style='{_WARN}'><b>Check needed:</b> {path} exists, but its public file "
                f"{_code(public_key_path(self.key_path).name)} is missing. Nothing was changed. "
                "Ask the person helping with setup, or pick another key below.</p>"
            )
        else:
            text = (
                f"<p style='{_WARN}'><b>Check needed:</b> {_code(public_key_path(self.key_path))} exists "
                "without its private file. Nothing was changed. Ask the person helping with setup, "
                "or pick another key below.</p>"
            )
        self.key_status_label.setText(text)
        self.create_key_box.setVisible(state == "none")
        self.new_key_button.setVisible(state != "none" and not self.key_created)
        self.new_key_button.setEnabled(not self._busy)
        self.create_key_button.setEnabled(not self._busy)
        self.other_key_button.setEnabled(not self._busy)
        self._key_page_widget.completeChanged.emit()

    def _show_passphrase_fields(self, show: bool) -> None:
        self.passphrase_fields.setVisible(show)
        if not show:
            self.passphrase_edit.clear()
            self.passphrase_again_edit.clear()

    def _create_key(self) -> None:
        wants_passphrase = self.use_passphrase_check.isChecked()
        passphrase = self.passphrase_edit.text() if wants_passphrase else ""
        if wants_passphrase and not passphrase:
            problem = "Type a passphrase, or untick the passphrase box."
        else:
            problem = passphrase_problem(passphrase, self.passphrase_again_edit.text() if wants_passphrase else "")
        if problem:
            QMessageBox.warning(self, "Check the passphrase", problem)
            return
        key_path = self.key_path
        keygen = self._detect_tools().keygen
        comment = f"{self.username_edit.text().strip()} QRIS Rsync Manager"

        def task(_report, _cancel) -> ConnectResult:
            result = create_key(key_path, passphrase, keygen, comment)
            return ConnectResult(result.returncode == 0, result.output)

        def finished(result: ConnectResult) -> None:
            if result.ok:
                self.key_created = True
                self._passphrase = passphrase
                self.passphrase_edit.clear()
                self.passphrase_again_edit.clear()
            else:
                QMessageBox.warning(
                    self, "The key was not created", result.message or "ssh-keygen reported a problem."
                )

        self._start_task(task, finished)

    def _choose_other_key(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self, "Select your private key (not the .pub file)", str(self.key_path.parent)
        )
        if chosen:
            self.use_key(chosen)

    def use_key(self, chosen: str | Path) -> None:
        path = Path(chosen)
        if path.suffix.lower() == ".pub":
            path = path.with_suffix("")
        if path.suffix.lower() == ".ppk":
            QMessageBox.warning(
                self,
                "PuTTY key",
                "A PuTTY .ppk file is not the key format this app uses. Pick an OpenSSH key, or create a new one.",
            )
            return
        self.key_path = path
        self.key_created = False
        self.connected = False
        self._passphrase = ""
        self._registered_as = None
        self._refresh_key_page()

    # --- Page 4: connect the key to QRIScloud ------------------------------------------

    def _connect_page(self) -> QWizardPage:
        page = _StepPage(lambda: not self._busy and (self.connected or self.skip_connect_check.isChecked()))
        page.setTitle("Connect your key to QRIScloud")
        page.setSubTitle("QRIScloud must be given your public key once. The app does this for you.")
        layout = QVBoxLayout(page)
        layout.addWidget(
            _paragraph(
                "<p><b>The password QRIScloud asks for is your QSAC</b> (QRIScloud Services Access "
                "Credential): <b>6 words</b>. It is not your university password and not the key passphrase. "
                f'<a href="{QSAC_URL}">Get your QSAC at services.qriscloud.org.au/credential</a></p>'
                "<p>Have the QSAC ready, then click <b>Connect to QRIScloud</b>. If QRIScloud does not know "
                "your key yet, a small window asks for the QSAC so the app can log in once and add your "
                "<b>public</b> key to your account. You can paste it. It goes straight to the login and is "
                "never saved or logged. Your private key never leaves this computer.</p>"
            )
        )
        qsac_button = QPushButton("Open the QSAC page")
        qsac_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(QSAC_URL)))
        layout.addWidget(qsac_button)
        self.existing_passphrase_label = QLabel("Passphrase of this key (leave empty if it has none)")
        layout.addWidget(self.existing_passphrase_label)
        self.existing_passphrase_edit = QLineEdit()
        self.existing_passphrase_edit.setEchoMode(QLineEdit.Password)
        layout.addWidget(self.existing_passphrase_edit)
        self.connect_button = QPushButton("Connect to QRIScloud")
        self.connect_button.clicked.connect(self._connect)
        layout.addWidget(self.connect_button)
        self.connect_log = QPlainTextEdit()
        self.connect_log.setReadOnly(True)
        self.connect_log.setMaximumHeight(120)
        layout.addWidget(self.connect_log)
        self.connect_result_label = _paragraph("")
        self.connect_result_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.connect_result_label)

        self.connect_help = QWidget()
        help_layout = QVBoxLayout(self.connect_help)
        help_layout.setContentsMargins(0, 0, 0, 0)
        help_layout.addWidget(
            _paragraph(
                f"<p>If the login keeps being refused, do not keep retrying. {LOCKOUT_ADVICE} You can ask "
                "UQ ITS (for a UQ RDM collection) or QRIScloud support to register your public key instead. "
                "Send them only the public key; never the private file.</p>"
            )
        )
        copy_button = QPushButton("Copy my public key")
        copy_button.clicked.connect(self._copy_public_key)
        help_layout.addWidget(copy_button)
        support_button = QPushButton("Open QRIScloud support")
        support_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(QRIS_SUPPORT_URL)))
        help_layout.addWidget(support_button)
        self.skip_connect_check = QCheckBox("Skip for now: save the profile and connect later with Test SSH")
        self.skip_connect_check.toggled.connect(lambda _checked: page.completeChanged.emit())
        help_layout.addWidget(self.skip_connect_check)
        self.connect_help.setVisible(False)
        layout.addWidget(self.connect_help)
        layout.addStretch()
        self._connect_page_widget = page
        return page

    def _connection_identity(self) -> tuple[str, str]:
        return (self.username_edit.text().strip(), str(self.key_path))

    def _refresh_connect_page(self) -> None:
        if self._connected_as != self._connection_identity():
            self.connected = False
        needs_passphrase = not self.key_created and not self.connected
        self.existing_passphrase_label.setVisible(needs_passphrase)
        self.existing_passphrase_edit.setVisible(needs_passphrase)
        self.connect_button.setEnabled(not self._busy and not self.connected)
        if self._busy:
            self.connect_button.setText("Connecting…")
        else:
            self.connect_button.setText("Connected" if self.connected else "Connect to QRIScloud")
        self._connect_page_widget.completeChanged.emit()

    def _connect(self) -> None:
        profile = self.profile_template()
        passphrase = self._passphrase if self.key_created else self.existing_passphrase_edit.text()
        ssh_path = self._detect_tools().ssh
        identity = self._connection_identity()
        # A key QRIScloud may already know is tested first, so the password is
        # only asked for when it is needed (and not again after registering).
        try_key_first = not self.key_created or self._registered_as == identity
        self.connect_log.clear()
        self.connect_result_label.setText("")

        def task(report, cancel) -> ConnectResult:
            return connect_key(
                profile, passphrase, ssh_path, try_key_first=try_key_first, report=report, cancel_event=cancel
            )

        def finished(result: ConnectResult) -> None:
            colour = _GOOD if result.ok else _WARN
            shown = html.escape(result.message).replace("\n", "<br>")
            self.connect_result_label.setText(f"<p style='{colour}'><b>{shown}</b></p>")
            if result.registered:
                self._registered_as = identity
            if result.ok:
                self.connected = True
                self._connected_as = identity
                self._passphrase = passphrase
                self.existing_passphrase_edit.clear()
            else:
                self.connect_help.setVisible(True)

        self._start_task(task, finished)

    def _copy_public_key(self) -> None:
        try:
            self._copy_text(read_public_key(self.key_path))
        except ValueError as exc:
            QMessageBox.warning(self, "Public key", str(exc))
            return
        QMessageBox.information(self, "Public key", "Your public key was copied. Paste it into your message.")

    # --- Page 5: done ------------------------------------------------------------------

    def _done_page(self) -> QWizardPage:
        page = QWizardPage()
        page.setTitle("Setup finished")
        page.setSubTitle("Check the profile the app will use.")
        layout = QVBoxLayout(page)
        self.profile_summary_label = _paragraph("")
        layout.addWidget(self.profile_summary_label)
        layout.addStretch()
        return page

    def _refresh_done_page(self) -> None:
        profile = self.profile_template()
        if self.connected:
            status = f"<p style='{_GOOD}'><b>Connected:</b> the test login to QRIScloud succeeded.</p>"
        else:
            status = (
                f"<p style='{_WARN}'><b>Not connected yet:</b> after saving, select the profile and click "
                "<b>Test SSH</b> once your key has been registered.</p>"
            )
        if self.offer_profile_creation:
            ending = (
                "<p>Click <b>Save profile</b>. The app then opens your collection in the QRIScloud pane. "
                "Use a <b>Compare</b> button before your first transfer.</p>"
            )
        else:
            ending = "<p>Close this window and enter the same values in the profile form.</p>"
        self.profile_summary_label.setText(
            status
            + "<table cellspacing='8'>"
            f"<tr><td><b>Profile name</b></td><td>{_code(profile.name)}</td></tr>"
            f"<tr><td><b>Username</b></td><td>{_code(profile.username)}</td></tr>"
            f"<tr><td><b>Host</b></td><td>{_code(profile.host)}; the app also tries ssh2.</td></tr>"
            f"<tr><td><b>Remote path</b></td><td>{_code(profile.remote_path)}</td></tr>"
            f"<tr><td><b>SSH key</b></td><td>{_code(profile.ssh_key_path)}</td></tr>"
            f"<tr><td><b>rsync</b></td><td>{_code(profile.rsync_path)}</td></tr>"
            "</table><p>The profile does not store your QSAC or key passphrase.</p>" + ending
        )

    # --- Helpers -----------------------------------------------------------------------

    def _start_task(self, task, on_done: Callable[[ConnectResult], None]) -> None:
        if self._thread is not None:
            return
        worker = SetupTaskWorker(task)
        thread = QThread(self)
        worker.moveToThread(thread)
        worker.progress.connect(self._task_progress)
        worker.finished.connect(self._task_finished)
        worker.finished.connect(thread.quit)
        thread.finished.connect(self._thread_finished)
        run_when_started(thread, worker)
        self._worker, self._thread, self._on_task_done = worker, thread, on_done
        self._set_busy(True)
        thread.start()

    @Slot(str)
    def _task_progress(self, line: str) -> None:
        self.connect_log.appendPlainText(line)

    @Slot(object)
    def _task_finished(self, result: ConnectResult) -> None:
        on_done, self._on_task_done = self._on_task_done, None
        if on_done is not None:
            on_done(result)

    @Slot()
    def _thread_finished(self) -> None:
        thread, self._thread, self._worker = self._thread, None, None
        if thread is not None:
            thread.deleteLater()
        self._set_busy(False)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._refresh_key_page()
        self._refresh_connect_page()

    def _command_box(self, command: str, button_text: str) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        editor = QTextEdit()
        editor.setAcceptRichText(False)
        editor.setPlainText(command)
        editor.setReadOnly(True)
        editor.setMaximumHeight(76)
        layout.addWidget(editor)
        button = QPushButton(button_text)
        button.clicked.connect(lambda: self._copy_text(command))
        layout.addWidget(button)
        return container

    def _copy_text(self, text: str) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is None:
            QMessageBox.warning(self, "Clipboard unavailable", "Could not access the Windows clipboard.")
            return
        clipboard.setText(text)
