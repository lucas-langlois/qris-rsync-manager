# QRIS Rsync Manager

QRIS Rsync Manager is a Windows desktop app for moving research datasets between a local Windows workstation and QRIScloud QRISdata collections using MSYS2 `rsync` over SSH. It can also copy data directly between two collections without the data passing through the workstation.

The app is designed for practical QRIScloud workflows: side-by-side local/remote browsing, dry-run comparison, resumable uploads/downloads, live logs, progress display, and safe defaults.

Most users should download and run the `.exe` from the latest GitHub release. You do not need to install Python unless you want to develop or build the app yourself.

## Download the App

Download the latest Windows executable from:

```text
https://github.com/lucas-langlois/qris-rsync-manager/releases/latest
```

Use:

```text
QRISRsyncManager.exe
```

The `.exe` contains the Python application. You still need MSYS2 `rsync` and `ssh` installed separately because those are the transfer tools used by QRIScloud.

On first launch, Windows may show a security warning because this is not yet a code-signed application. Choose **More info** and **Run anyway** if you trust the downloaded release.

## Features

- Windows desktop GUI
- Side-by-side local and remote directory browser
- Fast repeat navigation with a bounded, session-only remote directory cache
- Current-folder or multi-item selection for uploads, downloads, and comparisons
- WinSCP-style file management in every pane: right-click menus, F2/F5/F6/F7/Del/Backspace keys,
  a `..` row, Cut/Paste moves, Copy/Paste, and Move to… and Copy to… folder pickers
- Drag and drop: within a pane it moves items, between panes (or from File Explorer) it uploads,
  downloads or copies them, always after a confirmation
- Create folders, rename, move, and safely remove selected items in any pane
- Local deletion uses the Windows Recycle Bin; remote deletion requires typed confirmation
- QRIScloud connection profiles
- Atomic profile saving, backup recovery, and isolation of malformed profile records
- SSH key authentication only: QRIScloud connections never fall back to a password login
- Keys without a passphrase by default; an optional passphrase is checked on this computer before any login and kept for the session only
- In-app first-time setup: checks for rsync and SSH, creates the SSH key, registers it with QRIScloud, tests the login and saves the profile, with no PowerShell needed
- Per-user QRIScloud host-key trust with protection against unexpected server identity changes
- Automatic fallback between `ssh1.qriscloud.org.au` and `ssh2.qriscloud.org.au`
- Upload and download with rsync
- Collection ↔ Collection mode for server-side copies between QRISdata collections
- Compare/dry-run for upload and download
- WinSCP-style **Synchronise** window: side-by-side differences, tick boxes and per-file direction, archive-aware
- Automatic, uncompressed TAR packaging for folders with many files of one type, with inventory files
- QRIScloud Medici tape-recall requests for visible remote files
- Live rsync log panel
- Progress bar with speed and ETA where rsync reports it, also shown in the window title (visible on the taskbar)
- Uploads and downloads survive a dropped connection: the app waits for QRIScloud, retries up to three times and resumes from the partial file (never after a login failure)
- Windows is kept awake while an operation runs (the screen can still lock), and a notification plus a flashing taskbar button tell you when an operation of a minute or more ends
- Responsive background scanning plus Stop/cancel for transfers, listings, archive preparation, recall, and sync selection
- Safe shutdown that cancels active operations and cleans up child processes
- Unicode and long Windows/UNC path support for packaged uploads
- Logs saved to `%APPDATA%\QRISRsyncManager\logs`

Release notes for every version are on the [GitHub releases page](https://github.com/lucas-langlois/qris-rsync-manager/releases).

## Install MSYS2, rsync, and SSH

Install MSYS2 before using the app. The app expects these tools at:

```text
C:\msys64\usr\bin\rsync.exe
C:\msys64\usr\bin\ssh.exe
```

The app checks for both programs. **First-time setup** skips the installation page when they are found, and shows the installation steps with a **Check again** button when they are not.

### Option A: Install MSYS2 with winget

Open PowerShell:

```powershell
winget install MSYS2.MSYS2
```

Then open **MSYS2 MSYS** from the Start Menu and run:

```bash
pacman -Syu
```

If MSYS2 asks you to close the terminal, close it, reopen **MSYS2 MSYS**, then run:

```bash
pacman -S --needed rsync openssh
```

Check from PowerShell:

```powershell
& "C:\msys64\usr\bin\rsync.exe" --version
& "C:\msys64\usr\bin\ssh.exe" -V
```

### Shared Windows servers and VMs

IT can install MSYS2 once at `C:\msys64` for all users of a shared Windows
machine. The `rsync.exe` and `ssh.exe` programs can be shared, but each user must
create and register their own SSH key and will have their own app profiles and
host-trust file. Package installation and updates may require IT or an
administrator to run the MSYS2 terminal; ordinary users can receive
`Permission denied` errors from `pacman` when the shared installation is not
writable.

### Option B: Install from the MSYS2 website

Download and install MSYS2 from:

```text
https://www.msys2.org/
```

Install to the default location, `C:\msys64`, then run the same `pacman` commands above.

## SSH Key Setup

The instructions below assume you already have a QRIScloud/UQ account and that this account has been granted access to the Q collection.

Have your QRIScloud username, collection ID (for example `Q0101`) and **QSAC** ready. The QSAC (QRIScloud Services Access Credential) is the password for QRIScloud: 6 words, from <https://services.qriscloud.org.au/credential>. It is not a university password.

### In the app (recommended)

**First-time setup** opens by itself for a new user, and from the **Profiles** menu beside the profile controls. It does every step in the app:

1. **Details**: QRIScloud username and collection ID.
2. **Transfer tools**: shown only when rsync, SSH or ssh-keygen is missing.
3. **SSH key**: uses `%USERPROFILE%\.ssh\qriscloud_ed25519` if it exists (never overwritten), otherwise creates it without a passphrase (your Windows login protects the file), or with one of at least 8 characters if you tick the passphrase box. Another existing key can be chosen instead.
4. **Connect**: tests the key. If QRIScloud does not know it, ssh logs in once with the QSAC, typed into a **QRIScloud login** window that says which password is meant, and appends the public key to `~/.ssh/authorized_keys`. The key is then tested again.
5. **Save profile**: the profile is saved and the collection opens.

The app never sees the QSAC: ssh shows the prompt through the askpass window and reads the answer itself. Only one password attempt is made per click, and a refused login is never retried on the second host, because repeated failures lock the account for ten minutes. If password login is refused, **Copy my public key** gives the line to send to UQ ITS or QRIScloud support.

### By hand

Create a QRIScloud SSH key if you do not already have one. `Ed25519` is simply the
secure type of SSH key being created; users do not need to configure or understand
the cryptography. `qriscloud_ed25519` is a suggested descriptive filename, not a
QRIScloud requirement:

```powershell
ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\qriscloud_ed25519"
```

Set the app profile SSH key path to the private key:

```text
C:\Users\<you>\.ssh\qriscloud_ed25519
```

Do not use the `.pub` file in the app. The `.pub` file is the public key you provide to QRIScloud:

```text
C:\Users\<you>\.ssh\qriscloud_ed25519.pub
```

A key without a passphrase is never asked for one. For a key with a passphrase, the app asks once and checks it on this computer before any login, so a wrong one (for example the QSAC) is refused without contacting QRIScloud. It keeps the passphrase in memory for the current app session only; it is not saved into the profile. Profiles that use the same SSH key file share it, so switching profile does not ask again. If QRIScloud rejects the key, the remembered passphrase is cleared, so a key with a passphrase is asked for again.

If you have forgotten a key's passphrase, open **First-time setup** and click **Make a new key instead** on the SSH key page. The old key files are kept; the new key gets a new name (`qriscloud_ed25519_2`) and is registered with your QSAC.

QRIScloud connections use the key only (`PreferredAuthentications=publickey`). In earlier versions, a key that would not unlock fell back to a password login, so typing the QSAC into the passphrase box logged in with the QSAC instead of the key.

On the first connection, the app automatically records the QRIScloud server identity in a per-user file under `%APPDATA%\QRISRsyncManager`. A new host is trusted once; an unexpected identity change is rejected. Users do not need to configure MSYS2 `known_hosts` manually, including on shared Windows servers.

Creating the key files does not register the key with the server. **First-time setup** registers it for you (see above); by hand, append the one line of the `.pub` file to `~/.ssh/authorized_keys` in your QRIScloud account. Never share the private key file.

See the official [QRISdata collection guide](https://www.qriscloud.org.au/support/qriscloud-documentation/93-using-qrisdata-collections) for account, collection path, host, and support details, and [Microsoft's OpenSSH key guide](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement) for Windows key-pair details.

## First Run

1. Start `QRISRsyncManager.exe`.
2. Create or select a profile.
3. Click **Test SSH**.
4. Select a local folder in the left pane (**Browse**, or **Places** for Desktop,
   Documents or a drive such as `L:`).
5. Browse the remote folder in the right pane. It is listed when the app opens;
   click **Load** to list another path.
6. Choose **Current folder** or **Selected items** under **Transfer scope**.
7. Use **Preview upload** before uploading.
8. Use **Upload folder** or **Upload selected items** to transfer data without deleting destination files.
9. Use **Preview download** before downloading.
10. Use **Download folder** or **Download selected files** to transfer data into the displayed local folder.

Each profile remembers the local and QRIScloud folders you last had open
(in `%APPDATA%\QRISRsyncManager\last_folders.json`) and reopens them next
time. A QRIScloud folder is reopened only if it is in the profile's collection.
Because the QRIScloud folder is listed as the app opens, a key with a
passphrase is asked for at start. If the listing
fails at start, the reason goes to the log and **Load** tries again.

A yellow bar under the Profile box shows anything that stops the app from
connecting (rsync or SSH not found, no username), with a **Fix** button.

## Organising Files and Folders

Each pane (local, QRIScloud, and the second collection pane) works like a
WinSCP file panel. All panes are folder trees: click a folder's arrow to look
inside it without leaving the current folder, or double-click it to open it.
QRIScloud folders are listed the first time you expand them and then
remembered until you click **Refresh**. Right-click an item, or use the keyboard while the file list
has focus:

| Action | Key | What it does |
| --- | --- | --- |
| Open | Enter | Open the selected folder |
| Up one level | Backspace | Go to the parent folder |
| Back / Forward | Alt+Left / Alt+Right | Return to a folder you had open (mouse side buttons work too) |
| Type a path | Ctrl+L | Type or paste a path; Enter opens it, Esc cancels |
| Filter this folder | Ctrl+F | Show only matching names |
| Refresh | F5 | Reload the folder listing |
| New folder… | F7 | Create a folder in the current folder |
| Rename… | F2 | Rename the selected item (name only) |
| Move to… | F6 | Pick a destination folder for the selected items |
| Cut, then Paste here | Ctrl+X, Ctrl+V | Cut items, open another folder of the same pane, paste to move them there |
| Copy, then Paste here | Ctrl+C, Ctrl+V | Copy items, open another folder in either pane, paste a copy there |
| Copy to… | | Pick a destination folder for a copy of the selected items |
| Copy path | Ctrl+Shift+C | Copy the selected (or current) path to the clipboard |
| Delete… | Del | Delete the selected items |

The path above each list is clickable: click any folder in it to go there, or
click the empty space (or the pencil) to type. Folders that do not fit are
under **…**. A QRIScloud path you type is used only after Enter or **Load**;
clicking elsewhere goes back to the open folder.

**Places** in each pane holds your favourite folders (**Add this folder to
favourites**), the last 10 folders you opened, and, for the local pane, common
folders and drives. Favourites are shared by all profiles and saved in
`%APPDATA%\QRISRsyncManager\places.json`. Opening one never changes the
selected profile.

**Filter this folder** takes part of a name or a pattern such as `*.jpg`.
Items it hides are never selected, so Delete, Move and **Selected items**
transfers cannot touch them. **Current folder** transfers and Synchronise still
include everything in the folder. The filter clears when you open another
folder. Click a column header to sort either pane.

Other ways to move items:

- Drag selected items onto a folder. In the QRIScloud panes you can drop them
  on the `..` row to move them up one level.
- Paste goes into the selected folder, or into the current folder when no
  single folder is selected.

Every move or copy inside a pane shows the exact source and destination and
asks for confirmation. Existing items are never overwritten.

A copy inside a QRIScloud pane runs on the QRIScloud server, so the data does
not pass through this PC. It uses more of the collection's quota, and files on
tape are recalled first, which can take hours.

**Dragging to the other pane, or Copy then Paste there, is a transfer.** It
uploads, downloads or copies between collections, exactly like the transfer
buttons, and asks before anything is sent. As with the buttons, a file with the
same name at the destination may be updated. You can also drag from File
Explorer onto the QRIScloud pane. Take one folder at a time, or any number of
files; for a whole project use **Send** or **Get**.

Good to know:

- Cut items can only be pasted in the pane you cut from.
- QRIScloud moves, and copies within a pane, stay inside the collection the items come from.
- Local Move to… and Paste can reach any folder on the same drive. Dragging
  a move stays within the displayed local folder.
- Keyboard shortcuts follow the buttons, so they do nothing while an operation
  is running.

## Profile Setup

Create or edit a profile with:

- Profile name, for example `Q8940`
- Username, for example your QRIScloud login
- Host, usually `ssh1.qriscloud.org.au`
- Collection ID, for example `Q8940`
- Remote path, usually `/data/Q8940`
- SSH port, usually `22`
- SSH key path
- rsync executable path, usually `C:\msys64\usr\bin\rsync.exe`

If the host is `ssh1.qriscloud.org.au` or `ssh2.qriscloud.org.au`, the app automatically tries the other host as a fallback.

### Use your profiles on another computer

The **Profiles ▾** menu (in the Profile box) has **Export profiles…** and
**Import profiles…**:

1. On this computer, choose **Export profiles…**, then all profiles or only the
   selected one, and save the file. It contains no passwords or passphrases.
2. On the other computer, open the app and choose **Import profiles…**. A plain
   `profiles.json` copied from `%APPDATA%\QRISRsyncManager` also works.

On import:

- Each profile's SSH key path is pointed at the same key file name in that
  user's `.ssh` folder.
- The rsync path is pointed at that computer's MSYS2.
- If a profile with the same name already exists, you choose to replace yours
  or keep yours.
- On a new install, the placeholder "Default QRIScloud" profile is replaced.

The SSH key itself is never exported. Copy it privately to the other computer,
or create and register a new key there (see the beginner guide).

## Automatic Archives

When **Upload folder** or **Preview upload** scans a directory tree, each
folder is checked independently. A folder is automatically packaged when more
than 50 of the regular files directly inside it share one file type, for
example 704 `.png` tiles or 300 `.csv` files. Case is ignored, and `.jpg/.jpeg`,
`.tif/.tiff`, `.mpg/.mpeg`, and `.htm/.html` count as one type. Size alone never
triggers packaging, so a few large rasters or videos upload as ordinary files
and stay directly usable on QRIScloud.

Each qualifying folder gets one uncompressed TAR archive named after the folder
and the file types it holds: a folder called `survey` with many `.jpg` photos
produces `survey_jpg.tar`, and one with many `.jpg` and `.json` files produces
`survey_jpg_json.tar`. The type in the name shows that the archive is not the
whole folder. It holds every file of each qualifying type plus files that share
their names, so shapefile sets (`.shp/.shx/.dbf/.prj`), sidecars such as
`IMG_0001.xmp` or `clip.mp4.json`, and `.aux.xml` files stay together. All other
files stay outside the TAR and are uploaded normally. Each TAR has a UTF-8
`.inventory.txt` file listing its filenames, sizes, and modification times.

Archives uploaded before v1.3.3 are named after the folder only (`survey.tar`).
Synchronise still recognises those: an up-to-date one is not sent again
under the new name.

When an archive would exceed 50 GB, it is split into numbered parts such as
`survey_jpg.part01.tar`, `survey_jpg.part02.tar`, and so on. Each part has its own
inventory, and related files always stay in the same part. A single file larger
than 50 GB gets a part of its own.

The confirmation window shows the proposed archives before work begins. The
source files are never modified or deleted. Because media files are normally
already compressed, the app uses `.tar` rather than `.tar.gz` to avoid costly
compression with little storage benefit.

A real upload sends the loose (non-archived) files first. It then builds and
uploads the archives one batch at a time: up to 20 GB of small archives, or
one bigger archive part. Each batch is uploaded and deleted before the next is
built, so a multi-TB backup needs little temporary space.

- **Where batches are built.** Beside the source folder, on the same drive. If
  that folder is read-only (for example the root of a mapped share such as
  `L:\`), they are built in a hidden `.<folder>.qris-upload-…` folder inside the
  source, which is never scanned or uploaded.
- **Free space for colleagues.** 5 GB is always left free on that drive. An
  archive part too big for the free space (parts can be up to 50 GB) is skipped
  and listed in the log, and the rest carries on. Free some space and run
  **Send** later to send it.
- **Folders that change.** If someone changes files in a folder while the upload
  runs, that folder's archive is skipped and listed in the log, and the rest
  carries on. The upload then ends with rsync code 23. Run **Send**
  later to send what was skipped.
- **Loose files on a share in use.** rsync code 24 (files vanished during the
  transfer) and 23 (some files could not be read) in the loose-file phase are
  reported, but the archives are still uploaded.
- **A failed batch.** If a batch still fails after the automatic retries, its
  temporary archives are deleted too, so no hidden copy fills the drive.
  Earlier batches are already on QRIScloud; run **Send** later and it
  builds and sends what is missing. If QRIScloud only refused some of a batch's
  archives (rsync code 23), the later batches still go up and the log lists the
  folders to check.
- **Receipts.** Each batch's archives are checksummed for the receipt just
  before they are deleted.

**Preview upload** does not build the potentially very large TAR files.
It compares the non-archived files and reports every planned TAR and inventory
as a payload that the real upload will create. During a real upload, archived
originals are excluded from the loose-file phase, each folder is checked again
just before its archive is built, and generated TAR/inventory files are always
refreshed without an expensive remote checksum.

### Large file shares

Files on Windows file servers that use data deduplication are ordinary files and
are scanned, archived and uploaded like any other file. (Before v1.3.2 they were
reported as "could not be scanned".) The file server's own `DfsrPrivate`,
`System Volume Information` and `$RECYCLE.BIN` folders are never uploaded.

For a backup of a whole shared workspace (hundreds of thousands of files, TBs):

- Upload one top-level folder at a time. Runs are shorter, and a problem in one
  folder does not hold up the rest.
- To resume or refresh a backup later, use **Send**. It skips archives
  that are already up to date on QRIScloud. **Upload** rebuilds and resends
  every archive.
- Auto-archiving suits finished folders full of small files. A change to any
  file in an archived folder means its whole archive is sent again.
- Uploads never delete anything on QRIScloud, so files deleted or renamed in the
  workspace stay there. QRIScloud keeps no versions.

If QRIScloud resets a connection during a packaged upload, the app keeps the
partial remote file and retries automatically with increasing delays. It tries
the other QRIScloud SSH host first and uses rsync block matching on recovery so
matching data already received can be reused. Authentication failures are not
automatically retried.

If no QRIScloud host answers before a batch (or the loose-file pass) starts,
the app waits 1, 3 and then 5 minutes, checking again after each wait, before
it gives up. Earlier batches stay on QRIScloud either way.

Automatic packaging applies to the current folder and to one explicitly selected
folder. Uploading individually selected files remains an exact selected-file
operation and does not package them. Folder uploads preserve the selected or
displayed folder name under the chosen remote destination.
Existing individual files already stored remotely are not deleted automatically.

Archive creation prefers Windows' built-in native `tar.exe`, with MSYS2 tar as a
fallback, for much faster streaming of large media collections. Folders with
names `tar.exe` cannot read correctly, such as Greek or Chinese letters, are
packed by the app itself. Every new archive is read back and must hold exactly
the files in its inventory before it is uploaded. The packaged
build supports long local and UNC paths beyond the traditional Windows
260-character limit. Packaging progress and failures are recorded in the
operation log even if rsync has not started.

## Remote File Management

The remote browser supports double-click navigation, **Back**, **Forward**, **Up**, **Refresh**, and a
session-only cache that makes revisiting directories immediate. Its
**Collection** dropdown lists your saved profiles by name (those that use the
same username as the selected profile); picking one opens that collection in
the pane without changing the selected profile. **Refresh**
always requests a new listing from QRIScloud.

You can create folders, rename, move, and delete selected remote items (see
**Organising Files and Folders**). Remote moves are constrained to the
collection being displayed and require confirmation. Remote deletion requires typing `DELETE`; collection roots and
unsafe paths are protected. Dragging within a pane moves items; dragging to the
other pane starts a transfer after you confirm it.

Local deletion moves explicitly selected files or folders to the Windows
Recycle Bin.

## Copy Between Collections

Switch **Mode** to **Collection ↔ Collection** to copy data from one QRISdata
collection to another, for example from `/data/Q0101` to `/data/Q0202`. The
local pane is replaced by a second QRIScloud browser. Pick a collection by
profile name from its **Collection** dropdown, or type any path, then click
**Load**. The right pane has the same dropdown, so either side can switch
collections quickly. Profiles only fill these lists; picking a collection does
not change the selected profile. The two panes must show different collections:
the collection open in one pane is greyed out in the other pane's dropdown, and
a copy within a single collection is refused (use **Copy to…** or **Move to…** for that).

The transfer buttons become **Compare/Copy left → right** and
**Compare/Copy right → left**. With **Current folder**, the source pane's
folder is copied into the destination pane's folder under its own name. With
**Selected items**, the selected files and folders are copied the same way.
The confirmation shows each source and where it will land.

How it works and what to expect:

- rsync runs on the QRIScloud SSH host, so the data never passes through your PC
  and your network speed does not matter.
- Both panes use the selected profile's account. That one account must have
  access to both collections.
- It is copy only. Nothing is deleted or moved, and `--delete` is never used.
  Files with the same name at the destination may be updated.
- The source's owner and group are not copied (`--no-o --no-g`). Copied files
  are owned the same way as files this account uploads.
- Files on Medici tape are recalled when rsync reads them, which can be slow.
  For large folders, recall them first (**Tape status and recall** menu).
- **Stop** closes the SSH connection. The server-side rsync normally stops
  within seconds, but may continue briefly, for example while it waits on a tape
  recall. Running the copy again skips files already copied.
- Transfer receipts are not written for collection copies.
- The `.afm` folder in each collection root is QRIScloud storage metadata that
  your account cannot read, so it is never copied.
- Both panes must be loaded before a copy starts, so the app knows both folders
  exist and are accessible.

## Recall from Tape

Files on tape show in blue-grey in the QRIScloud pane, with **File on tape** as
their type. The listing reads only each file's size and disk blocks, so looking
never starts a recall.

Before every real download, the app checks the same way which of the files to
download are on tape. If none are, the download starts at once. If some are,
the tape status window opens with three choices: **Recall now, then download**
(the download starts when the recall finishes), **Submit to Bunya** (download
later), or **Download anyway**. Comparisons skip this check.

The tape actions are in the **Tape status and recall ▾** menu, under the QRIScloud pane.

Choose **Check tape status…** to find out whether files are ready to download or
are on tape. It checks the selected QRIScloud items (files and folders, with
everything inside them), or the open folder when nothing is selected, and
shows:

- how many files are on disk and can be downloaded straight away
- which files are on tape, with their total size
- two ways to recall exactly those files:
  - **Submit to Bunya** (recommended): submits a Slurm recall job to UQ RCC's
    Bunya cluster. The recall keeps going after you close the app or turn off
    your computer. Bunya logins need your Bunya SSH key and MFA: the key
    passphrase and the MFA prompt open in small app windows, once per
    submission. Codes are never stored. Set your Bunya account, username, key
    (default `~/.ssh/bunya_ed25519`) and folder (default
    `/scratch/user/<username>/qris_recall`) in the window; the app remembers
    them. The job and its log go in that folder, and a copy of the job files is
    kept in `%APPDATA%\QRISRsyncManager\bunya_jobs`.
  - **Save job files only…**: saves the Slurm script and file list so you can
    copy them to Bunya and run `sbatch recall_medici_<date>.slurm` yourself.

Choose **Recall jobs on Bunya…** to follow jobs submitted from the app:

- **Check progress** asks QRIScloud how many of the job's files are back on
  disk, for example "3,150 of 4,201 files are back on disk (75%)". It uses your
  usual QRIScloud key, so no MFA is needed. This works because Bunya and
  QRIScloud share the same disk cache.
- **Show Bunya job log (MFA)** logs in to Bunya (one MFA approval) and shows
  the Slurm state, how many files were recalled or failed, and the end of the
  job log.

On Bunya, the job log (`recall_medici_<date>_<jobid>.log`) prints progress every
5 minutes and lists any files that could not be recalled, and
`recall_medici_<date>_<jobid>_done.txt` lists each finished file as `OK` or
`FAILED`. The job ends with status 1 if any file failed. The job follows
    [RCC's guidance](https://docs.hpc.rcc.uq.edu.au/guides/data/bunya-userdata-guide/):
    it runs on a compute node and recalls at most 4 files at a time. The Bunya
    account defaults to `a_jcu_hpc`.
  - **Recall now**: runs from the app over SSH. Fine for a few files, but the
    app must stay open until it finishes.

The check reads no file data, so it never starts a recall itself.
QRIScloud keeps recent files on disk and moves older ones to tape. A file on
tape still lists with its full size but leaves only a tiny stub on disk, and
that is what the check looks for. Files of 4 KB or less cannot be told apart
and are counted as on disk.

Choose **Recall files in this folder now** when visible files have been migrated from QRIScloud
disk cache to Medici tape. The action requests retrieval; it does not download
the files. Recall runs in cancellable batches, reports periodic status, and can
fall back between the two QRIScloud SSH hosts.

## Synchronise

The three **Synchronise** buttons under the panes are the main way to move
files. The blue **Send** button (its label names both folders, for example
**Send Survey2024 → drone…**) opens the window with only uploads ticked, the
blue **Get** button with only downloads ticked, and **Synchronise both
ways…** with both. Each compares the current local folder with the current
QRIScloud folder side by side, like WinSCP's synchronise view. The app reads
both folders (name, size and modified time), then opens a window listing only
the differences. The top line says what will happen ("Download 2 item(s) ·
Upload 2 item(s)"). When ticked downloads are on tape, a purple banner says how
many, with **Untick files on tape** and **Recall them first…** (which closes
the window and offers the usual recall choices, here or on Bunya). The remote
listing includes block counts, so this costs no extra login.

Each row's **Action** says what happens to it:

| Action | Meaning | Default |
| --- | --- | --- |
| **↑ Upload** (green) | Only on this computer, or newer here; 📦 rows upload as a `.tar` archive | Ticked |
| **↓ Download** (blue) | Only on QRIScloud, or newer there | Ticked |
| **? Check** (amber) | Same time but a different size, or a name that differs only in capitals (`photo.jpg` and `Photo.JPG` are one file on Windows, two on QRIScloud) | Unticked: you decide |
| **Skip** (grey) | Unticked: not copied | |

- Tick or untick any row. Click the **Action** cell to swap a file's direction.
- **Direction** resets the ticks: **Both ways** (newer file wins),
  **Upload only**, or **Download only**.
- **Show** narrows the list, with a count on each button: **All**, **Ticked**,
  **Uploads**, **Downloads**, **To check** (conflicts and files that would
  replace a newer copy) and **On tape**. The name filter works on top of it.
- Select several rows (Shift/Ctrl-click) and use **Selected rows ▾** or the
  right-click menu to tick, untick, upload or download them.

The blue button names what it will do ("Download 2 and upload 2"). It asks for
confirmation, then uploads the ticked files and, if that succeeds, downloads
the ticked files. Both write transfer receipts.

Automatic archives are handled the same way as **Upload folder**:

- A folder that qualifies for archiving appears as one 📦 row, not one row per
  file. Uploading it packs it into `folder.tar` first.
- The app knows an archive on QRIScloud is up to date without opening it: the
  uploaded inventory is generated from the files, so its size and time are
  compared with what the local files would produce. A matching archive is
  counted as "already the same".
- If the folder differs from its archive on QRIScloud, the row says **Archive
  differs: sending replaces it** and shows **? Check**, unticked. Sending
  rebuilds the archive from exactly the files now in the folder and replaces
  the one on QRIScloud, so any archived file no longer here is lost from
  QRIScloud. The app cannot tell an added file from a deleted one without
  opening the archive (which may be on tape), so every replacement is your
  decision: **Tick all** leaves these rows alone, and sending one asks you to
  type `REPLACE`. When the archive's `.inventory.txt` files on QRIScloud are
  bigger than the ones the folder would produce now, the note says **Archive on
  QRIScloud may hold files not here**: files were almost certainly deleted
  here. That size check only sees a net loss; a folder refilled with as many
  new files looks like an ordinary change.
- An archive upload that was cut off (a `.tar` without its inventory, or
  missing parts, while every part that has an inventory still matches) says
  **Archive upload not finished**. It stays ticked and needs no typed word:
  **Send** finishes it. A `.tar` of the same name with no inventory for another
  reason (made by hand, or its inventory deleted) is treated the same way.
- Archives that exist only on QRIScloud start unticked, are left out of
  **Tick all**, and are counted at the top ("2 archive(s) kept only on
  QRIScloud"). Downloading one copies the whole `.tar`; to unpack it, or to
  get only some of its files, use **Get files from this archive…** (below).

**Keeping raw data only on QRIScloud.** To archive a folder (for example raw
imagery), send it, check the result line, then delete it on this computer.
Later comparisons list its archives as kept only on QRIScloud and never
download them unless you tick them. Do not put new files back into a folder
with the same name: use a new folder name, or the next **Send** offers to
replace the archive.

**Uploading a folder that is already packed on QRIScloud.** **Upload folder**,
and dragging or pasting a folder, first check QRIScloud. If the packed copy
there differs from your folder, nothing is sent. The app says which folders are
affected and offers **Compare first…**, which opens the Synchronise window for
that folder so you can choose what to send.

**Getting files back from an archive.** Right-click a `.tar` in the QRIScloud
pane and choose **Get files from this archive…** (or double-click it). The app
reads the archive's inventory and lists its files; tick the ones you need, or
**Tick all** to unpack everything. QRIScloud's own `tar` sends only the ticked
files, so the rest of a large archive never crosses the network. They go into
the folder open on the left, inside the same subfolder the archive sits in on
QRIScloud, with their original modified times. Details:

- Only archives made by this app (with a `.inventory.txt` beside them) open.
- If the archive or its inventory is on tape, the app offers a recall first:
  getting any file reads the whole archive.
- Files already here with the same size and time are skipped, so after a
  **Stop** or a lost connection, **Run again** carries on. A different file
  with the same name is never replaced; the result names it.
- Files are written to `.qris-receipts\incoming` first and moved into place
  only when complete.
- The app notes each file in `.qris-receipts\from-archives.tsv` in that
  folder, with the version of the archive it came from. While the file is
  unchanged and that same archive is still on QRIScloud, Synchronise counts it
  ("got from an archive on QRIScloud, not sent back") instead of uploading a
  loose copy or offering to replace the full archive with a smaller one.
- An edited file is sent like any new file in a folder of 50 such files or
  fewer. In a bigger folder, Synchronise shows the folder as **? Check**,
  because sending it would replace the full archive with the files here; to
  send just the edited file, use **Upload selected files**.
- **Upload folder** never archives a folder that holds files got from an
  archive. It skips that folder, says so, and points to Synchronise.
- About 200 files a second come out of an archive (one small shell per file on
  QRIScloud), so unpacking 150,000 files takes about 12 minutes.

Nothing is ever deleted on either side. Files that exist on only one side are
copied across or left alone.

If nothing matches and the QRIScloud folder contains a folder with the same
name as your local folder, the window offers to compare with that folder
instead. This catches the common slip of opening the parent folder you
uploaded into.

Notes:

- Empty folders are not included.
- Very large QRIScloud folders can take a while to list. Use **Stop** to cancel.
- **Preview upload** and **Preview download** still run an rsync dry run and
  show its output in the log.

## Long transfers

Uploads, downloads and Synchronise downloads keep going without you:

- If no QRIScloud host answers before the transfer starts, the app waits 1,
  3 and 5 minutes and checks again.
- If the connection drops (rsync exit codes 10, 12, 30, 35), it waits 10, 30
  and 60 seconds and retries, on the other host when it can, continuing from
  the partial file. A login that QRIScloud refuses is never retried.
- While anything runs, Windows is asked not to sleep. This needs no admin
  rights. It cannot stop an IT idle logoff or a restart, and signing out of
  the computer stops the app. Closing a Remote Desktop window without signing
  out does not.
- When an operation that took a minute or more ends, a Windows notification
  appears and the taskbar button flashes.

While a job runs, the line above the progress bar says which step is under
way (for example "Building archive batch 3 of 28"). The bar covers the whole
job: for a packaged upload that means the loose files, building every archive
and sending it. Time left appears once there is enough to estimate it. The raw
rsync log is behind **Show details (log)**; it opens by itself after a
comparison and after a failure the app cannot explain.

When a transfer ends, a coloured line under the progress bar says in plain
words how it went (green: done, yellow: done with warnings or stopped, red:
failed) and offers one next step: **Run again** for the same upload,
download or collection copy (it continues where it stopped), **Synchronise…**
for packaged uploads and Synchronise runs, **First-time setup…** when
QRIScloud refused the key, or **Open log folder** for anything else.

Collection ↔ Collection copies, tape recall and file actions are not retried.

## Logs

Logs are saved to:

```text
%APPDATA%\QRISRsyncManager\logs
```

Other app data, including profiles and temporary file lists, is saved under:

```text
%APPDATA%\QRISRsyncManager
```

## Transfer Receipts

Every real upload or download that transfers at least one file writes a
receipt: the date, profile, collection, host, and each transferred file with its
size, modification time, and MD5 checksum. Packaged uploads list the TAR and
inventory files they sent. Compare/dry-run operations write no receipt.

Each receipt has two files with the same name, for example
`20261111T120922Z_upload.json` and `20261111T120922Z_upload.md5`. Receipts
are never overwritten, so they build up a history of transfers.

Receipts are stored in a hidden `.qris-receipts` folder inside the folder that
was synced, and nowhere else:

- **Uploads**: in the local folder and in the matching QRIScloud folder. For
  example, uploading `D:\Surveys\img` to `/data/Q0101/project` writes receipts
  to `D:\Surveys\img\.qris-receipts\` and
  `/data/Q0101/project/img/.qris-receipts/`.
- **Downloads**: in the local download folder only. Nothing is written to
  QRIScloud during a download.
- **Interrupted transfers**: a local receipt ending in `_incomplete` records
  what was sent before the failure. Nothing is uploaded for it.

`.qris-receipts` folders are never transferred as ordinary data and are ignored
by **Synchronise**.

File paths in a receipt are relative to the synced folder. The checksums come
from rsync itself: rsync computes each file's MD5 while transferring it, and the
receiving side checks it, so writing the receipt reads nothing a second time,
even after a multi-TB upload. (A file rsync reports no checksum for is hashed
locally instead.) To check the files later, run this from the synced folder on
QRIScloud or an HPC system:

```bash
md5sum -c .qris-receipts/20261111T120922Z_upload.md5
```

This reads every listed file, and files on tape are recalled first.

Receipts written before v1.3.4 use SHA-256 and a `.sha256` file; check those
with `sha256sum -c` instead.

## Safety Defaults

Default rsync flags:

```text
-a -v -h --progress --partial -W --outbuf=N --info=progress2 --human-readable
```

Important QRIScloud choices:

- `-W` is enabled to avoid rsync checksum/delta behavior that can be costly for stale QRIScloud data.
- `-c` is not used by default.
- Uploads give new files and folders the collection's group and let the group change them, so
  colleagues with write access to the collection can edit or delete them. Items already on
  QRIScloud keep their permissions, and new items take the group of the folder they are put in.
  Files keep their dates; uploaded folders show the date of the upload.
- `--delete` is not implemented.
- Mirror/delete mode is intentionally absent.
- `--append-verify` is not used with `-W` because rsync rejects that flag combination.

SSH keepalive options:

```text
ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=10
```

## Troubleshooting

### SSH test times out

Try again, or switch between `ssh1.qriscloud.org.au` and `ssh2.qriscloud.org.au`. The app also attempts automatic fallback between these hosts.

### Connection reset by peer

First confirm that WinSCP or MSYS2 SSH can connect from the same machine. A
temporary QRIScloud connection limit can cause the first attempt to reset; wait
briefly and try **Test SSH** again. The app automatically tries both QRIScloud
SSH hosts. If MSYS2 SSH has never connected for this Windows user, use
**First-time setup** to register the key and let the app establish its per-user
host trust.

### Permission denied

Check:

- username
- SSH key path points to the private key, not `.pub`
- the public key is registered with QRIScloud
- passphrase is correct

### Progress bar does not move

The app uses rsync `--outbuf=N` and `--info=progress2`, but rsync may still spend time building the incremental file list before progress begins.

### Synchronise seems slow

The comparison recursively lists the selected QRIScloud folder. This can be slow for large QRIScloud folders. Use **Stop** to cancel it.

## Developer Setup

Most users do not need this section. Use it only if you want to run the app from source, change the code, run tests, or build a new `.exe`.

This project uses Python 3.11+.

### Run From Source

With conda:

```powershell
cd qris_rsync_manager
conda create -n qris-rsync-manager python=3.11 pip
conda activate qris-rsync-manager
python -m pip install -r requirements.txt
python -m app.main
```

With a project-local conda environment:

```powershell
cd qris_rsync_manager
conda create -p .\envs\qris-rsync-manager python=3.11 pip
conda activate ".\envs\qris-rsync-manager"
python -m pip install -r requirements.txt
python -m app.main
```

### Run Tests

```powershell
cd qris_rsync_manager
.\run_tests.ps1
```

Tests do not require live QRIScloud access, rsync execution, or network access.

The test wrapper creates a project-local temporary directory for pytest and removes it when the test run finishes. This avoids Windows/OneDrive temp-directory permission issues.

### Build the EXE

Install packaging dependencies and build:

```powershell
cd qris_rsync_manager
.\packaging\build_pyinstaller.ps1
```

The build script uses the project-local conda environment at `envs\qris-rsync-manager`.
For a fresh environment, install the project into that environment first:

```powershell
.\packaging\build_pyinstaller.ps1 -Install
```

The executable is written to:

```text
dist\QRISRsyncManager.exe
```

### Build the PDF Guide

The printable beginner guide is generated from `WINDOWS_BEGINNER_TUTORIAL.md`.
Edit the Markdown, then rebuild (requires the `packaging` extras, which include
ReportLab):

```powershell
.\envs\qris-rsync-manager\python.exe packaging\build_tutorial_pdf.py
```

The PDF is written to:

```text
dist\QRIS_Rsync_Manager_Windows_Guide.pdf
```

### Create a GitHub Release

After building the executable:

```powershell
git tag v1.5.0
git push origin main v1.5.0
gh release create v1.5.0 .\dist\QRISRsyncManager.exe .\dist\QRIS_Rsync_Manager_Windows_Guide.pdf --title "QRIS Rsync Manager v1.5.0" --notes-file <notes outside the repo>
```

Release notes live only in the GitHub release description. Do not add `RELEASE_NOTES_*.md` files to the repository; write the notes in a temporary file outside the repo (or use `--notes` / the web editor).

If GitHub CLI is not authenticated:

```powershell
gh auth login -h github.com
```
