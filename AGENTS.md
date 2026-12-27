# QRIS Rsync Manager Agent Instructions

QRIS Rsync Manager is a Windows desktop PySide6 application for reliable rsync-based uploads, downloads, and comparison against QRIScloud QRISdata collections, plus server-side copies between collections.

Primary users are researchers moving large datasets between Windows workstations, QRIScloud storage, and HPC environments. The app should feel familiar to WinSCP/FileZilla users, but it is deliberately narrower and safer.

## Priorities

Always prioritize:

1. Reliability
2. Simplicity
3. Safe transfers
4. Windows compatibility
5. Maintainability
6. UI polish

Do not over-engineer. Keep the first working solution simple, testable, and resilient.

## Technical Stack

Use:

- Python 3.11+
- PySide6
- `subprocess` with argument lists and `shell=False`
- JSON settings/profiles
- PyInstaller packaging
- MSYS2 rsync/ssh as the preferred transfer tools

Avoid:

- Electron or web frontends
- Docker or WSL requirements
- admin-only workflows
- Linux-only assumptions

The app must run as a normal Windows executable.

## QRIScloud Defaults

QRIScloud collections use remote paths like:

```text
/data/Q0101
```

Generate the default remote path from the collection ID:

```python
f"/data/{collection_id}"
```

Preferred hosts:

- `ssh1.qriscloud.org.au`
- `ssh2.qriscloud.org.au`

Also support `data.qriscloud.org.au`, but prefer ssh1/ssh2 for direct host fallback.

## MSYS2 and Paths

Assume MSYS2 is installed at:

```text
C:\msys64
```

Detect:

```text
C:\msys64\usr\bin\rsync.exe
C:\msys64\usr\bin\ssh.exe
```

Path handling belongs in `app/core/paths.py`. Support spaces, Unicode, and long Windows paths. Convert Windows paths to MSYS-style paths where needed, for example:

```text
C:\Users\Lucas\Data
/c/Users/Lucas/Data
```

## Rsync Rules

Build rsync commands in `app/core/rsync_command.py` only. Always use subprocess argument lists and never `shell=True`.

Default transfer flags:

```text
-a -v -h --progress --partial -W --outbuf=N --info=progress2 --human-readable
```

Uploads add `UPLOAD_ACCESS_OPTIONS`, so new files and folders take the collection's group and are writable by it, and items already on QRIScloud keep their permissions. Without them, `-a` sent the Windows modes (755/644) and removed the setgid bit, leaving uploads in the user's personal group (found 22 Dec 2026). `--omit-dir-times` is there because only a folder's owner may set its date: without it, an upload into a colleague's folder would end with code 23. Keep the umask at 0002, not 0007: older uploads outside the collection's group are readable by colleagues only through the "other" bits.

Do not use `-c` by default. QRIScloud documentation warns checksum/delta behavior can be costly for stale data.

Do not use `--delete` or mirror mode unless explicitly designed later with strong confirmations.

Do not combine `--append-verify` with `-W`. Current MSYS2 rsync rejects that combination.

The one sanctioned exception to `-W` is recovery: when `resume_partial=True` (automatic retry after a dropped connection), `-W` is removed and `--no-whole-file` is added so rsync can reuse partial remote data. Keep this limited to retries.

Add `--protect-args` only when the remote path contains shell-special characters, so normal collection paths stay compatible with older receivers.

Collection ↔ Collection copies (`build_collection_copy_command`) run rsync on the QRIScloud host over ssh, using `COLLECTION_COPY_RSYNC_OPTIONS`. They are copy only: no `--delete`, no `--remove-source-files`, no moves. Keep `--no-o --no-g` so the source collection's owner and group are not carried into the destination. Do not add `--timeout`, because reads can block on Medici tape recall. Keep `--exclude=.afm/`: each collection root has a root-owned, unreadable `.afm` folder that would otherwise fail a whole-collection copy. Both paths must be inside a QRISdata collection, source and destination must be in different collections (compared by collection ID, so `/data/Qxxxx` and `/QRISdata/Qxxxx` count as the same), and the destination must not be inside a source.

SSH keepalive defaults:

```text
ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=10
```

## Security

Never:

- store passwords or passphrases in plain text
- log passwords, passphrases, or private key contents
- concatenate shell command strings for execution

QRIScloud connections are key-only (`KEY_ONLY_OPTIONS`, `PreferredAuthentications=publickey`) in rsync transports, the SSH test and `build_remote_ssh_base`. Without it, a key that would not unlock fell back to a password login: users typed the QSAC into the passphrase box and logged in with it (found 20 Dec 2026), and each typo was a failed password attempt toward the lockout. Only Bunya passes `key_only=False`, because it asks for an MFA code. Keys have no passphrase by default (the user's decision on 20 Dec 2026: the key lives in the Windows profile, protected by the Windows login); a passphrase is optional. `_get_session_passphrase` checks the key locally first (`passphrase_opens_key`): no question for a key without a passphrase, and a passphrase that does not unlock the key is refused before any login. Passphrases may be held in memory for the current app session only, and are passed to ssh through the askpass helper (`app/core/askpass.py`). The session cache is keyed by SSH key file (`passphrase_cache_key`), so profiles sharing a key share it. It must be cleared when ssh reports the key was rejected (`ssh_key_was_rejected`), so a mistyped passphrase is never reused.

QRIScloud host keys are trusted per user. Do not weaken the check that rejects an unexpected server identity. `ssh_host_key_options` puts quotes around a `known_hosts` path with a space: without them ssh read it as several missing files and accepted a changed identity without a warning (found 28 Dec 2026).

First-time setup (`app/core/first_setup.py`, `app/gui/setup_guide_dialog.py`) does the whole setup in the app, so users never open PowerShell:

- The tools page is skipped when rsync, ssh and ssh-keygen are found (the shared VM already has MSYS2). The app does not install MSYS2 itself.
- `create_key` never overwrites: it refuses when the key or its `.pub` exists. A passphrase reaches ssh-keygen through the askpass helper, never `-N` on the command line (checked with OpenSSH 10.3 on 18 Dec 2026). Only an empty passphrase (the default) uses `-N ""`, which holds nothing secret.
- `run_register_key` adds the public key to `~/.ssh/authorized_keys` over a password login. The password is the user's QSAC (QRIScloud Services Access Credential, 6 words, from https://services.qriscloud.org.au/credential), not a university password; it is typed into the interactive askpass window, so the app never holds it. Every page that mentions it must name the QSAC and keep it apart from the key passphrase: the first live user mixed them up (18 Dec 2026). A full registration was run live that day. Keep `NumberOfPasswordPrompts=1` and never try the second host after a refused login (`_connection_failed`): repeated failures lock the account for ten minutes. QRIScloud offered `publickey,gssapi-keyex,gssapi-with-mic,password` on 18 Dec 2026.
- `connect_key` checks an existing key's passphrase locally (`passphrase_opens_key`) before any login.
- Setup commands and Bunya logins go through `run_login` (`app/core/login_process.py`), which holds ssh in a Windows job (`_ProcessGroup`), so closing the wizard also closes ssh's password window. Ending ssh alone left that window open and froze the wizard, because `taskkill /T` cannot follow MSYS2's child processes (checked live on 18 Dec 2026).
- The other host is tried only after a known network error (`_NETWORK_ERRORS`). Anything unclear counts as a login attempt.
- Setup opens by itself only from `show()`, while the single profile is the untouched placeholder (`needs_first_time_setup`). Do not open it from `MainWindow.__init__`: tests build the window.
- Wizard tests must inject `detect_tools` and `key_path`, so they never depend on this computer's MSYS2 or touch the real `~/.ssh`.

Profile export and import (`export_profiles`, `read_profile_file`, `adapt_profile_to_this_computer`, `merge_imported_profiles` in `app/core/profiles.py`) must never include secrets or private keys. Import accepts the export format or a copied `profiles.json` (with or without a BOM) and points key and rsync paths at the current computer.

## GUI and Background Work

Keep GUI code in `app/gui/` and core logic in `app/core/`.

Long-running work must never freeze the GUI. Start every worker with `run_when_started(thread, worker)` (`app/gui/worker_thread.py`), never `thread.started.connect(worker.run)`: with PySide6 6.12 the plain connection runs an overridden `run` (`SyncUploadWorker`, `FallbackCommandWorker`) on the GUI thread even after `moveToThread`, which froze the window for a whole Synchronise upload. A test enforces this. A dialog with a worker overrides `done` (Escape skips `closeEvent`) and closes only once its thread has ended: deleting a running `QThread` ends the whole app. Use worker threads for:

- SSH tests
- remote directory listing
- rsync upload/download/dry-run
- sync comparison scans

Stream live output into the log panel and save logs to:

```text
%APPDATA%\QRISRsyncManager\logs\
```

The UI should be lightweight, responsive, and practical. Prefer obvious controls and actionable messages over decorative UI.

## File Management and Sync

Remote and local file management already exists. Keep the current guardrails when changing it:

- Remote commands (mkdir, rename/move, delete) are built in `app/core/remote_ops.py` with `shlex` quoting and path validation.
- Remote file actions are shared by both remote panes through the `side` argument (`"right"` or `"left"`) in `main_window.py`. Drag, Move to… and Paste all go through `_move_remote_items`, which reuses `build_remote_move_into_command`.
- Remote moves stay inside the collection the items come from. Collection roots and unsafe paths are protected (`is_dangerous_remote_path`). Rename is name-only.
- Never trim the end of a QRIScloud path in core code: a name may end in a space or `\r`, and without it a delete or move acts on another item (`data ` became `data`). Read a pane's path field with `remote_folder_text`, which trims only text someone typed.
- Remote panes are folder trees (`RemoteMoveTree` in `app/gui/drag_views.py`). Expanding a folder lists it in the background through `RemoteFolderLoader` (read-only, its own thread, results cached). Double-click opens a folder.
- Remote trees select entries by stored path, never by row position, because the `..` row and the "Loading…" note rows are display-only and never part of the entries list. Entries inside expanded folders are stored on their items; selected-file downloads keep their subfolder.
- Layout: upload buttons sit under the left pane, download buttons and the **Tape status and recall ▾** menu under the QRIScloud pane (outside the pane boxes, so they stay visible when Collection ↔ Collection mode swaps the left pane). The three tape menu items click hidden buttons, so they follow the same enabled rules. Test SSH is in the Profile box, with Edit… and the **Profiles** menu (New, Delete, First-time setup, save/export/import); the line under it shows the last login (`connection_status_html`, set by listings and the SSH test, reset on profile change). The step line, Stop, progress bar, result row and **Show details (log)** share one activity card (`_activity_card`). The QRIScloud pane says how many files in the open folder are on tape (`remote_tape_label`).
- Navigation (`app/gui/path_bar.py`, `app/core/places.py`) is the same in all three panes: `NavigationRow` (Back, Forward, Up, Refresh, clickable path) plus a `FilterBox` and a **Places** menu. The pane's `QLineEdit` still holds the path; `PathBar` only shows it as folders. Back and Forward follow the Up button's enabled state. A folder enters the history and the recent list only once it was opened. Favourites and recent folders are in `places.json`.
- Items hidden by the filter must never be acted on: read selections through `selected_remote_entries` / `selected_paths`, which skip them, never through `selectedItems` or `selectedRows`. `RemoteMoveTree.clear` takes the rows out before Qt clears the tree: Qt alone froze the window for over 5 minutes on 150,000 rows that had been filtered. The filter never changes what **Current folder** transfers or Synchronise include.
- Right-click menus and keyboard shortcuts (`app/gui/pane_actions.py`) are scoped to the file list widget and gated on the matching button's enabled state.
- Cut/Paste is internal (not the system clipboard), bound to the pane it was cut from, consumed by any paste attempt in that pane (a refused paste in another pane keeps it), and cleared on profile change. Copied items (`_copied`) are kept after a paste, may be pasted in either pane, and replace the cut list (and the other way round).
- Copies inside a pane never replace anything and always ask: local ones through `app/core/local_copy.py` (`.qris-part` name until whole, links left out), QRIScloud ones through `build_remote_copy_into_command` (rsync on the host, same collection only, `--chmod=Dg+s` so new folders pass on the collection's group; `-g` ended with code 23 on 22 Dec 2026, because the storage refused `chgrp` on a folder, `--partial-dir` so a file has its name only once whole; that is what makes `--ignore-existing` safe for **Run again**; `resume=True` skips the check for taken names, so it is used only once rsync has printed its first line). Local copies compare real paths (`os.path.realpath`), because a mapped drive, its network path and a junction can all lead back into the source.
- Local drag moves stay inside the displayed folder. Local Move to… and Paste may reach any folder on the same drive and refuse other drives.
- Remote deletion requires the user to type `DELETE`.
- Local deletion sends items to the Windows Recycle Bin (`app/core/local_delete.py`) and never deletes permanently.
- Drag, Cut/Paste and Move to… move items within one pane only. A drag to the other pane, or Copy then Paste there, is a transfer (`_transfer_items`): it goes through the same functions as the buttons and must always show their confirmation before anything is sent. File Explorer drags are accepted only on the QRIScloud pane, never in Collection ↔ Collection mode. The panes decide through `takes_from` (`_takes_drag`), which follows the transfer buttons' enabled state.

Do not add chmod, mirror, or `--delete` behavior. Any new destructive action needs a confirmation at least as strong as the existing ones.

**Get files from this archive…** (`app/core/archive_extract.py`, `app/gui/archive_extract.py`) runs GNU tar on QRIScloud: `tar -xf ARCHIVE --no-wildcards --null -T - --to-command=...` with the ticked names on stdin, NUL-separated. Each member comes back as `size NUL mtime NUL name NUL data` (checked live with GNU tar 1.26 on 20 Dec 2026: odd names, `LC_ALL=C`, a missing name gives exit 2, and killing ssh ends the remote tar). Keep these rules:

- Treat the stream as untrusted (`ArchiveStreamWriter`). Write only names that were asked for, that are bare names (`is_safe_member_name`) and whose size matches the inventory.
- Write to `.qris-receipts/incoming`, set the time, then rename. Never replace an existing local file (`choose_members` keeps a different one and reports it).
- Retry while Windows reports the file busy (`_retry_while_busy`); a new file was held open by something within milliseconds of closing.
- Check the `.tar` and its inventory for tape (`build_archive_info_command`, `find -printf`) before reading either, and route a stub to the tape recall.
- Inventory comments are only the lines before the column titles; a member may be named `#1.jpg`.
- Record every file got in `.qris-receipts/from-archives.tsv`. `build_sync_plan(extracted=...)` skips a recorded, unchanged file while its archive is still on QRIScloud, both as a loose row and as a smaller archive that would replace the full one. The record holds the inventory's size and time (`find -printf %T@`), so an archive replaced under the same name no longer counts.
- `PackagedUploadWorker` holds back (`prepare_upload_package(hold_back=...)`, `holds_extracted_files`) every archive folder that holds such a file: archiving it would replace the full archive under the same name without a question.
- Check ssh's exit 255 before reporting members as missing, and never try the other host after "Permission denied".

Medici tape recall (`app/core/medici.py`) only requests retrieval. It does not download files.

**Check tape status** (`build_tape_status_command`, `app/gui/tape_status.py`) must stay read-only: it lists size and allocated blocks with `find -printf` and never opens file data, because reading a file on tape starts a recall. A file over 4 KB that uses less than half its size on disk is on tape: tape stubs use 0-1 blocks (checked live on /data/Q5722, a 7.7 MB photo on tape used 1 block). Files of 4 KB or less are always counted as on disk, because GPFS keeps them in the inode. The rule is `is_on_tape` in `app/core/remote_dirs.py`; remote listings include `%b` so panes mark files on tape (`RemoteEntry.on_tape`, `TAPE_COLOUR`). Real downloads from `_start_resolved_rsync` first run `TapeStatusWorker` (`_check_tape_before_download`); a failed check never blocks the download, Stop does. Synchronise downloads are not checked separately: the Synchronise window already shows which ticked downloads are on tape.

Large recalls go to Bunya as a Slurm job (`write_bunya_recall_job`), because RCC requires recalls to run on a compute node, not a login node, with at most 4 concurrent recalls. The app writes the script and an explicit file list (recall_medici does not recurse reliably) with Unix line endings. **Submit to Bunya** (`app/core/bunya.py`, `BunyaSubmitWorker`) sends both over one SSH login and runs `sbatch`; nothing else runs on Bunya. Bunya needs key + MFA, so that connection uses `build_interactive_askpass_environment`: ssh runs the app itself with `--askpass` (`app/gui/askpass_prompt.py`), which shows the prompt and returns the answer on stdout. Never store or log MFA codes, and keep `NumberOfPasswordPrompts=1` so a wrong code cannot trigger repeated MFA pushes.

Bunya and QRIScloud share the same disk cache (checked live on 26 Nov 2026: identical block counts from both sides, and files recalled on Bunya appear on disk on QRIScloud). So **Tape status and recall → Recall jobs on Bunya… → Check progress** (`app/gui/recall_jobs.py`) checks a job's own file list from QRIScloud with the normal key and no MFA; only **Show Bunya job log** logs in to Bunya. Submitted jobs are recorded in `%APPDATA%\QRISRsyncManager\bunya_jobs\jobs.json`. Send file lists to ssh as bytes with `\n` line endings: text-mode pipes on Windows add `\r` to every path. Paths handed to `recall_medici` are passed through `glob_escape`, because it expands every argument as a glob pattern.

For sync selection, compare:

- relative path
- file size
- modified timestamp

The Synchronise window (`app/gui/sync_dialog.py`, rules in `build_sync_plan` in `app/core/sync_compare.py`):

- It is the main way to move files: the blue **Send** and **Get** buttons (labels name both folders through `short_folder_name`, `PRIMARY_BUTTON_STYLE`) and **Synchronise both ways…** (`_sync_buttons`, left of the transfer scope under the panes) open it with `MODE_UPLOAD`, `MODE_DOWNLOAD` or `MODE_BOTH` preset (`_sync_mode`, kept on Compare again). The expert buttons under the panes stay.
- The remote manifest includes `%b`, so `FileRecord.on_tape` marks downloads on tape (note, purple banner with **Untick files on tape** and **Recall them first…**, which returns `RECALL_TAPE` so `_recall_sync_downloads` opens `TapeStatusDialog` with the real QRIScloud names) without another login.
- Readability: only the Action cell is coloured (↑ Upload, ↓ Download, ? Check, Skip); the summary line and the blue main button say what will happen; **Show** buttons (`shows`, `SHOW_CHOICES`) filter with counts; **Selected rows ▾** and the right-click menu share `_add_row_actions`.

- Never deletes. One-sided rows can only be copied across or skipped.
- Defaults: the newer copy wins; conflicts (same time, different size) and archives that exist only on QRIScloud start unticked.
- A folder that qualifies for automatic archiving is one row. Its members are never uploaded loose; uploading it builds the archive through `prepare_upload_package` (see `SyncUploadWorker`).
- An archive is up to date when the remote inventory's size and mtime match what `archive_expectations` computes locally. Do not read remote archives or inventories: they may be on tape.
- Replacing an archive drops every archived file that is no longer local, and without reading the inventory (it may be on tape) an added file cannot be told from a deleted one. So every `ARCHIVE_CHANGED` row starts unticked as **? Check**, **Tick all** skips it (and `REMOTE_ARCHIVE` rows), and sending one needs the typed word `REPLACE` (`REPLACE_WORD`), like remote delete needs `DELETE`. `ARCHIVE_SHRUNK` (`_remote_archive_holds_more`: remote inventories per archive name larger than the local ones, or missing) only sharpens the note; it sees a net loss of lines and nothing else. A part counts as different only when an inventory for it exists and does not match. A `.tar` without its inventory (the inventory is sent after it, and `--partial` keeps a cut-off `.tar` under its real name) or a missing part is `ARCHIVE_UNFINISHED`: ticked by Send, no typed word, so resuming after a failed upload still works. **Upload folder** and dropped or pasted folders check first (`_check_existing_archives`, `ExistingArchivesWorker` in `app/gui/archive_guard.py`): when the plan has archives, the app lists the `.tar` and inventory files on QRIScloud and applies the same `build_sync_plan` rules. An archive that differs stops the upload and offers the comparison; there is no "upload anyway", because Synchronise already has the typed `REPLACE`. A failed check also sends nothing. Do not replace this with `--ignore-existing`, because a retry would then skip a half-sent `.tar` kept by `--partial`.
- The remote listing prunes `.afm` and `.qris-receipts`.
- `SyncFilterProxy` sorts and filters a list of row numbers in Python. Do not go back to `QSortFilterProxyModel`: it calls Python twice per comparison and froze the window for 15 s with 20,000 rows.
- QRIScloud tells `a.jpg` from `A.JPG`, Windows does not. A QRIScloud file whose name differs from a local one only in capitals is `CASE_DIFFERS` (one row, both directions), and any further spelling is `CASE_DUPLICATE` (download only). Both start unticked and **Tick all** skips them, because rsync would replace the local file without a warning. Compare with `os.path.normcase`, never `casefold` ("ß" is not "ss" on a drive).
- Uploads run first. Downloads start only if the upload exited 0. Both write receipts.

No live QRIScloud access should be required for unit tests.

## File Count Warnings

Before upload, scan local folders and warn when there are very high file counts or many tiny files. Recommend archiving when appropriate.

## Automatic Archives

Planning and building live in `app/core/archive_upload.py`. The README documents the thresholds (more than 50 direct files of one type per folder, 50 GB parts). Keep README and code in sync when they change.

Rules:

- Never modify or delete source files.
- Name archives `<folder>_<types>.tar` (`PILOT_txt.tar`, `.partNN.tar` for parts) so the name never suggests the whole folder. Synchronise must keep recognising the pre-1.3.3 `<folder>.tar` names (`legacy_archive_name`) so old archives are not re-sent.
- Use uncompressed `.tar` with a UTF-8 `.inventory.txt` sidecar. Keep files that share a base name (sidecars, shapefile sets) in the same archive and part.
- Prefer Windows `tar.exe` and fall back to MSYS2 tar. Names, folders and paths `tar.exe` cannot take (`_tar_exe_can_take`: not plain ASCII, starting with `@` or `-`, or beyond the classic path limit) are packed with Python's `tarfile` instead: `tar.exe` turned `α1.jpg` into `a1.jpg` and still exited 0, so the file was missing from an archive whose inventory listed it (found 28 Dec 2026).
- Every new archive is read back and compared with its member list (`_check_archive_members`) before it can be uploaded. Never remove this: the receipt and Synchronise trust the inventory, so nothing else would notice a missing file. Archives made before this check may be affected, and Synchronise cannot tell.
- Compare/dry-run must not build TAR files.
- Remove temporary packages after success, cancel and failure. Nothing reuses a failed batch (Synchronise rebuilds from the source), and a hidden leftover on a shared drive takes colleagues' space. If removal fails, log the folder.
- Real uploads send loose files first, then build and upload archives in batches (`plan_archive_batches`, `PackagedUploadWorker._upload_archives_in_batches`, up to 20 GB or one bigger part each), deleting each batch before building the next and hashing it for the receipt first (`hash_phase_now`). Batches are built beside the source, or inside it (hidden `.<name>.qris-upload-*`, excluded from scans and rsync) when the parent is read-only, as share roots are. Keep `ARCHIVE_TEMP_RESERVE_BYTES` free on that drive for colleagues; parts that cannot fit are skipped and reported, never fatal.
- Never use `tempfile.mkdtemp` on a share: on Windows it retries "access denied" 10,000 times (looks like a hang). Use `_make_work_dir`.
- The loose-file pass sends an exact `--files-from` list (`_loose_upload_names`, written by `prepare_upload_package(write_loose_list=True)`): every folder, so empty ones are created, and every non-archived file. Never let rsync walk the archived files. It stats a file before applying an exclude rule, and MSYS2 (mounts are `noacl`) opens every file it stats to see if it is a program: 50-100 files/s on a cold USB disk, so about 35 minutes for a tree of 146,000 archived files and 713 loose ones, against 19 seconds for a dry run through the list (measured on 7 Dec 2026). A mostly-loose tree gains nothing: rsync still stats every listed file, and reads the whole list before the first transfer. List folders without a trailing slash (with one, rsync also sends their files). A folder the list scan cannot read is reported and ends the pass with code 23.
- The exclude rules (`_folder_filter_rules`: keep subfolders, keep its loose files, leave out the rest) are still written beside the list. A test checks real rsync sends the same files either way. Never write one exclude line per archived file: rsync checks every path against every rule, and 775,000 per-file lines cost ~8 ms per path (hours on a 1.2M-file share).
- Before each tar command, `_write_tar` reads that command's small members (up to `READ_AHEAD_MAX_FILE_BYTES`, 2 MiB) with `READ_AHEAD_THREADS` (8) readers (`_read_ahead`), so tar finds them in the Windows file cache. On the two USB exFAT disks tested, a cold small file cost about 9 ms to open and under 1 ms to read, so the time is in opening files one at a time. Measured on 7 Dec 2026 through `_write_tar` itself, read-ahead off against on, alternating batches of cold files: 8.1 against 16.5 files/s on one disk (21,600 files, during heavy stalls on that drive) and 42 against 56 on the other (5,400 files). The gain depends on the drive: raw reads with 1 against 8 readers gave 55-73 against about 590 files/s on the first disk in its good moments, 64 against 74 on the second, and 18 against 123 on one L: folder. Files of 0.3-3 MB gained about 2x in raw reads and files over 3 MB nothing, hence the size limit. Keep it bounded to one tar command (about 900 names) so the cache never has to hold more than tar is about to read, keep it silent on errors (tar reports unreadable files), and keep the archive bytes identical with and without it (tested). tar's append commands do not slow down as the archive grows (checked with 9,000 files).
- Analysis must not stat every ancestor of every folder: on a network share each stat is a round trip. Only the root is validated during the scan; scandir entries already prove subfolders are normal directories.
- A folder that changes during the upload is skipped and reported (final code 23); the rest continues. rsync 23/24 in the loose phase do not stop the archives, and in one archive batch do not stop the later batches.
- Dates before 1970 and after 3000 exist on old and damaged files, and `datetime.fromtimestamp` fails on them on Windows: use `utc_from_ns` (`app/core/receipts.py`). Keep the inventory text of normal dates unchanged, because Synchronise compares the inventory's size.
- Windows Server deduplicated files (reparse tag 0x80000013) are ordinary files. Use `is_link_or_junction` (`app/core/paths.py`), never the bare reparse-point attribute: only name-surrogate tags (symlinks, junctions) are links. `os.scandir` reports the attribute on dedup files and `os.stat` does not. `DfsrPrivate`, `System Volume Information` and `$RECYCLE.BIN` are left out of scans and uploads.
- Receipt checksums come from rsync (`TRANSFER_RECORD_OPTIONS`: `--out-format=%i %C %n%L`, `--checksum-choice=md5`), parsed by `TransferCollector`. Never re-read transferred files to hash them (multi-TB uploads); hash locally only files rsync gave no checksum for. md5 is forced because two current rsyncs otherwise pick xxh128. QRIScloud runs rsync 3.4.1 (checked 27 Nov 2026).
- File names may contain characters Windows forbids (Mac Finder `Icon\r` files). MSYS2 stores them as U+F000 + code on Windows; map QRIScloud names with `remote_name_as_windows` before comparing, and write every `--files-from` list with `write_rsync_file_list` (NUL-separated, `--from0`, real names, through `rsync_list_entry`: rsync skips an entry starting with `#` or `;` as a comment and exits 0, so those get `./` in front). Split remote listings on `\n` only, never `str.splitlines`.
- Do not retry authentication failures automatically.
- Real uploads and downloads (`FallbackCommandWorker(resumable=True)`, Synchronise downloads included) share `TransferRetryMixin` with the packaged upload: host waits, retries on `RETRYABLE_RSYNC_EXIT_CODES` with `resume_partial`, one receipt collector across attempts. Dry runs, collection copies and remote file commands run once.
- `_start_worker` refuses while a QRIScloud listing runs, so `_current_thread_finished` runs `after_finish` before it refreshes the QRIScloud pane, and passes the refresh on to an operation that follows. The other order stopped the downloads of Synchronise both ways and of a recall.
- `_start_worker` asks Windows to stay awake (`set_keep_awake`, `app/core/keep_awake.py`, no admin) until the chain of operations ends (Synchronise starts its download from `after_finish`), then notifies once if it took `NOTIFY_AFTER_SECONDS` or more. Transfers started with `show_result=True` end with a result row (`summarize_result`, `app/core/result_summary.py`) and one next step. **Run again** (`run_again`) rebuilds the same worker from the captured arguments, never from the panes, with a fresh `ReceiptPlan`. Packaged uploads and Synchronise point to Synchronise instead, because a rerun would rebuild every archive. The overall bar uses `JobProgress` (`app/core/activity.py`): `PackagedUploadWorker` (and `SyncUploadWorker`) emit `job_size` and one `stage` per step (loose pass, then build and upload of each batch, each weighted by bytes). Receipt checks do not move the bar. The log (`log_output`) stays the full record but is hidden behind **Show details (log)** (`show_details` in settings.json); it opens by itself when `ResultSummary.show_log` is set or an operation without a summary fails.
- When no host answers before a transfer starts (each archive batch, the loose pass), `_wait_for_host` waits `HOST_WAIT_SECONDS` (1, 3, 5 minutes) and checks again before giving up, because both QRIScloud hosts can time out briefly (8 Dec 2026: this abandoned 9 of 28 batches). It never waits after an authentication failure, and Stop ends the wait.
- Selected-file uploads are exact and are never packaged.

## Error Handling

The app should not crash on:

- invalid paths
- missing rsync/ssh
- SSH permission errors
- network timeouts
- cancelled transfers
- malformed rsync progress output

Make errors clear and actionable.

## Tests

Keep tests focused and offline. At minimum cover:

- profile save/load
- rsync command generation
- SSH command generation
- remote listing parsing
- sync comparison logic
- progress parsing
- file scan warnings
- archive planning and packaged-upload recovery
- remote/local file operation guards
- worker cancellation and GUI shutdown

Run tests with:

```powershell
.\run_tests.ps1
```

The wrapper manages a project-local pytest temp directory and cleans it up.

## Packaging

Package with PyInstaller using:

```powershell
.\packaging\build_pyinstaller.ps1
```

Target executable:

```text
dist\QRISRsyncManager.exe
```

`run_tests.ps1` and the build script prefer the project-local environment at `envs\qris-rsync-manager`.

The packaged app should detect MSYS2 rsync/ssh on startup and allow custom executable paths.

### Git workflow

- Work on a branch, never commit straight to `main`.
- When the work is done and tested, always push the branch, open a PR and merge it into `main` with a merge commit (not squash). Do not leave PRs open waiting for the user unless they ask.
- For stacked PRs, merge the bottom one first, then point the next one at `main` and check it is still mergeable before merging it.
- After merging, switch the local copy to `main` and pull, so local `main` matches GitHub.
- Once a branch is merged, delete it on GitHub and locally (`git push origin --delete <branch>`, `git branch -d <branch>`), after checking it is contained in `origin/main`.

### Release notes

Release notes go in the GitHub release description only (`gh release create ... --notes-file <file outside the repo>`). Never commit `RELEASE_NOTES_*.md` or similar notes files to the repository. Attach `QRISRsyncManager.exe` and the guide PDF to the release.

### Shared distribution folders

Users run the app from shared team folders, not from GitHub downloads. After every new executable build that is meant for users, copy both `dist\QRISRsyncManager.exe` and `dist\QRIS_Rsync_Manager_Windows_Guide.pdf` to **both** folders:

```text
L:\RES_MEG\NESP\How To Do Everything\Data Storage Hard-drives\QrisCloud\QRISCloud transfer app
L:\RES_MEG\NFCSecure\Custom Apps\QRISCloud transfer app
```

- Rebuild the guide PDF (`packaging\build_tutorial_pdf.py`) first if the tutorial changed.
- Run the tests and smoke-test the new executable before copying.
- Copy to a temporary `.incoming` name, check the SHA-256 hash against `dist\`, then rename over the old file, so users never open a half-copied executable.
- People run the app straight from these folders, so the old executable may be open. Replacing it then fails, and Windows can leave the old file "delete pending" with no runnable `.exe` in the folder until that person closes the app. Do not force it. Keep retrying the rename in the background, and tell the user which folder is waiting.
- Verify the final hash in both folders and report the result.
- The beginner guide tells users to open the app from the same shared folder as the guide. Do not put these paths in the guide.

## Development Guidance

When uncertain, choose the simpler, safer, more maintainable implementation. This is a research utility tool; reliability matters more than cleverness.
