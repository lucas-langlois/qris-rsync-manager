"""Before Upload folder: would it replace an archive on QRIScloud that differs from the folder here?"""

from __future__ import annotations

from app.core.archive_upload import UploadArchivePlan, archive_expectations, subset_upload_plan
from app.core.archive_extract import holds_extracted_files
from app.core.profiles import Profile, fallback_hosts, profile_with_host
from app.core.sync_compare import (
    RemoteManifestCollector,
    SyncStatus,
    build_archive_manifest_command,
    build_sync_plan,
    split_manifest_lines,
)
from app.gui.archive_extract import SSH_CONNECT_FAILURE, STOPPED, ArchiveInfoWorker, _auth_failed


class ExistingArchivesWorker(ArchiveInfoWorker):
    """Lists the archives under *remote_root* (no file is read) and compares them like Synchronise does.

    Result: ``would_replace``, the folders whose archive differs, or None when the check failed.
    """

    def __init__(
        self, profile: Profile, plan: UploadArchivePlan, remote_root: str, ssh_path: str, passphrase: str = ""
    ) -> None:
        super().__init__(profile, remote_root, ssh_path, passphrase=passphrase)
        self.plan = plan
        self.remote_root = remote_root
        self.would_replace: list[str] | None = None

    def _run(self) -> int:
        for host in fallback_hosts(self.profile):
            if self._cancelled.is_set():
                return STOPPED
            self.output.emit(f"Checking for archives already on QRIScloud ({host})...\n")
            code, text = self._ssh(
                build_archive_manifest_command(
                    profile_with_host(self.profile, host), self.remote_root, self.ssh_path, not self.passphrase
                )
            )
            if code == SSH_CONNECT_FAILURE and not _auth_failed(text):
                self.output.emit(text)
                continue
            if code != 0:
                self.problem = f"Could not check for archives on QRIScloud (code {code}).\n{text.strip()}"
                return code
            remote = RemoteManifestCollector()
            for line in split_manifest_lines(text):
                remote.feed_line(line)
            if remote.malformed_line_count:
                self.problem = f"Unexpected answer from QRIScloud: {remote.malformed_examples[0]}"
                return 1
            if not remote.records:
                self.would_replace = []
                return 0
            # The upload itself leaves out folders that hold files got from an archive.
            sent = {folder.relative_folder for folder in self.plan.folders if not holds_extracted_files(folder.folder)}
            try:
                expected = archive_expectations(subset_upload_plan(self.plan, sent), self._cancelled)
            except Exception as exc:  # Usually a file that changed since the scan.
                self.problem = f"Could not compare this folder with its archives: {exc}"
                return 1
            rows = build_sync_plan({}, remote.records, expected).items
            self.would_replace = [
                row.path for row in rows if row.status in (SyncStatus.ARCHIVE_CHANGED, SyncStatus.ARCHIVE_SHRUNK)
            ]
            return 0
        self.problem = "No QRIScloud host could be reached."
        return SSH_CONNECT_FAILURE


def replace_warning(folder_name: str, would_replace: list[str]) -> str:
    """What to tell the user, in plain words. *would_replace* holds paths below the folder ('' is the folder)."""
    names = [path or folder_name for path in would_replace]
    if len(names) == 1:
        what = f"“{names[0]}” is already packed into an archive on QRIScloud, and the files here are not the same."
    else:
        shown = "\n".join(f"- {name}" for name in names[:8])
        more = f"\n... and {len(names) - 8:,} more" if len(names) > 8 else ""
        what = (
            f"{len(names):,} folders are already packed into archives on QRIScloud, "
            f"and the files here are not the same:\n\n{shown}{more}"
        )
    return (
        f"{what}\n\n"
        "Uploading now would replace the packed copy with only the files that are here. "
        "Any file you have deleted from this computer would be lost from QRIScloud too.\n\n"
        "Nothing has been sent. Compare first to see the differences and choose what to send."
    )
