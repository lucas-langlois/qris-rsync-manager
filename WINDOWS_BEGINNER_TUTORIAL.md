# QRIS Rsync Manager
## A Windows setup and first-transfer guide

For researchers who have already been invited to their QRIScloud collection.

The app sets up the connection for you, step by step, and then you practise with one small text file. You do not need Python, PowerShell or programming experience.

**Setup happens inside the app.** The first time you open it, **First-time QRIScloud setup** starts by itself. You can also open it later from the **Profiles** menu beside the **Profile** controls. This PDF explains each of its pages and then walks you through your first transfers.

Read one step, do it, then check the expected result before continuing.

### What the app does

An **upload** copies files from your computer to QRIScloud. A **download** copies them back. The app uses **rsync**, a file-copying program, over **SSH**, an encrypted connection to the server. MSYS2 supplies these programs on Windows. After each transfer, the app writes a **receipt**: a dated list of the files it moved, with a checksum for each one.

The left browser shows **Local** files on your computer. The right browser, **QRIScloud**, shows the files in your collection. A **path** is a file or folder's address, such as `C:\Users\Alex\Documents\Research`.

### Your route through this guide

1. Confirm your account details.
2. Open the app from the shared folder.
3. Install MSYS2, only if the app says the transfer tools are missing.
4. Install rsync and OpenSSH, only if they are missing.
5. Create your SSH key in the app.
6. Connect the key to QRIScloud in the app.
7. Save your profile.
8. Browse your collection.
9. Compare and upload a tiny test folder.
10. Download the test file into a separate folder.
11. Understand folder destinations, automatic archives, and transfer receipts.
12. Organise files and copy between collections.
13. Resolve common problems.

On a computer where MSYS2 is already installed, such as the shared virtual machine, the app skips steps 3 and 4 by itself.

### What you will be asked to type

Setup asks for three things. Have them ready:

- your **QRIScloud username** and **collection ID** (step 1);
- your **QSAC**, once, in a small login window (step 6).

After setup the app connects with your SSH key, so you never type the QSAC again.

### Your QRIScloud password is the QSAC

The **QSAC** (QRIScloud Services Access Credential) is the password for QRIScloud. It is **6 words**. It is not your university password. Get it, or look it up, at [services.qriscloud.org.au/credential](https://services.qriscloud.org.au/credential) before you start.

The QSAC is only for registering your key (step 6). Never type it anywhere else: if the app ever asks for an **SSH key passphrase**, that is a different secret (see step 5).

Example names such as **Alex**, **uqabcdef**, and **Q0101** are illustrations. Replace them with your details.

<!-- pagebreak -->

## 1. Confirm your account details

You have already been invited through [QRIScloud services](https://services.qriscloud.org.au/services). This guide assumes that your QRIScloud account has access to the collection. An SSH key lets you log in; it does not grant collection access.

1. Have your invitation or collection information open.
2. Write down the **QRIScloud username** that received access. Use the username, not your email address. It is the one that goes with your QSAC.
3. Open [services.qriscloud.org.au/credential](https://services.qriscloud.org.au/credential) and have your **QSAC** (6 words) ready. Keep it in your password manager.
4. Find the **collection ID**, a capital `Q` followed by four digits, such as `Q0101`. A collection is the shared storage area for your research data.
5. If the invitation shows only a project name, ask the person who invited you for its Q number and the exact login identity they added. Ask whether you have permission to upload, as well as to read files.

**Checkpoint:** you know your username, your QSAC, your collection ID, and whether you can write to the collection. The official [UQ RDM collection guide](https://www.qriscloud.org.au/support/qriscloud-documentation/93-using-qrisdata-collections) explains why the account identity matters. This guide does not require you to create another portal account.

## 2. Open the app

You do not download or install the app. It is kept in the same shared folder as this guide, and that copy is always the latest version.

**Window: File Explorer.**

1. Open the shared folder where you found this guide.
2. Double-click **QRISRsyncManager.exe**. It may take a moment to open.
3. If Windows shows a security or SmartScreen warning, check that you opened the file from that shared folder. If your institution permits it, choose **Run**, or **More info** then **Run anyway**. If IT blocks it or the option is unavailable, ask IT for help.

If you cannot open the shared folder, ask the person who manages the app for your team.

**Expected result:** the app opens with profile controls at the top, Local and QRIScloud browsers, transfer buttons, and a progress bar with the step under way. The detailed log opens with **Show details (log)**. On your first visit, the **First-time QRIScloud setup** window opens on top of it.

The executable contains the application itself. The transfer programs (rsync and SSH) come from MSYS2, which is installed separately. The app checks for them and tells you if they are missing.

<!-- pagebreak -->

## Use the in-app setup

If the setup window is not open, click **Profiles** beside the **Profile** selector at the top of the app, then **First-time setup…**. Use **Next** and **Back** to move through its pages. **Next** stays grey until the step on the page is done.

| Setup page | What happens | PDF step |
| --- | --- | --- |
| Enter the details you were given | You type your QRIScloud username and collection ID. | 1 |
| Install the transfer tools | Shown only if rsync or SSH is missing. | 3-4 |
| Your SSH key | The app finds your key, or creates one with the passphrase you choose. | 5 |
| Connect your key to QRIScloud | The app registers the key with your QSAC, then tests the login. | 6 |
| Setup finished | You check the summary and click **Save profile**. | 7 |

You can close the setup window at any time and open it again later. It never overwrites an existing key, and running it twice does not register the key twice.

<!-- pagebreak -->

## 3. Install MSYS2 (only if the tools are missing)

**Skip steps 3 and 4 if the setup window went straight from your details to "Your SSH key".** That means rsync and SSH are already installed, as they are on the shared virtual machine.

If the setup window shows **Install the transfer tools**, the programs were not found. On a shared or managed computer, ask IT to install them: ordinary users usually cannot.

**Window: your web browser and the MSYS2 installer.**

1. Click **Open the official MSYS2 website** in the setup window, or open the [official MSYS2 website](https://www.msys2.org/).
2. Download the installer offered for your computer. If you are unsure which installer matches your machine, ask IT.
3. Run the installer and keep the installation folder `C:\msys64`.
4. Complete installation. The installer may open a UCRT64 terminal. Close that window.

**Window: MSYS2 MSYS.** A **terminal** is a window where you type commands. Open Start, type `MSYS2 MSYS`, and open that shortcut. In the setup window, click **Copy MSYS2 install commands**, or type the commands below. Run them one line at a time:

```bash
pacman -Syu
```

`pacman` is MSYS2's software installer and updater. When asked whether to proceed, type `Y` and press Enter.

If it says all MSYS2 processes must close, accept that request. Reopen **MSYS2 MSYS**, then run the same command again.

**Checkpoint:** the update completes without errors. After any requested restart, the second run must also finish. It may say there is nothing to do.

The restart procedure follows [MSYS2's updating instructions](https://www.msys2.org/docs/updating/). If you see permission, download, or signature errors, use step 13 before continuing.

## 4. Install rsync and OpenSSH (only if they are missing)

**Window: MSYS2 MSYS.** Run:

```bash
pacman -S --needed rsync openssh
```

Type `Y` if asked. OpenSSH supplies `ssh.exe` and `ssh-keygen.exe`; the latter creates your login key. The official package pages list [rsync](https://packages.msys2.org/packages/rsync) and [OpenSSH](https://packages.msys2.org/packages/openssh).

**Window: QRIS Rsync Manager.** Go back to the setup window and click **Check again**.

**Expected result:** the page shows **Ready** in green and **Next** becomes available. If it still lists a missing program, check that MSYS2 is in `C:\msys64` and run the package command again.

<!-- pagebreak -->

## 5. Create your SSH key in the app

An **SSH key pair** consists of two files in the `.ssh` folder of your Windows user folder. The app uses the private file to prove your identity; QRIScloud holds the matching public file.

| File | What it is |
| --- | --- |
| `qriscloud_ed25519` | Private key. It stays on your computer. Never email, upload to your research collection, or share it. |
| `qriscloud_ed25519.pub` | Public key. This is the part QRIScloud is given. It ends in `.pub`. |

`Ed25519` is the name of the key type. `qriscloud_ed25519` is the filename the app uses, not your username. [Microsoft's key guide](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement) explains the pair and why the private key must stay private.

**Window: First-time QRIScloud setup, page "Your SSH key".**

### If the page says a key was found

You already have `qriscloud_ed25519` and its `.pub` file. The app uses them and changes nothing. Click **Next**. If that key has a passphrase, you need it in step 6. If you have forgotten it, click **Make a new key instead**.

### If you do not have a key yet

1. Click **Create my key**. The key is saved in your Windows user folder, so your Windows login protects it, and the app connects without asking for anything.
2. Optional: to also protect the key with a passphrase, tick **Also protect the key with a passphrase** before clicking **Create my key**, and type a new passphrase of at least 8 characters twice. **This is not your QSAC.** Nobody can recover it for you, and the app asks for it once each time you open the app.

**Expected result:** the page shows **Ready** in green with the path of your new key, and **Next** becomes available.

### If you want to use another key

Click **Use a key I already have…** and pick the **private** file (the one without `.pub`). Its `.pub` file must be in the same folder. A PuTTY `.ppk` file is a different format and cannot be used.

If the page says a key file exists without its partner, the app has changed nothing. Ask the person helping with setup before deleting or replacing any key file.

## 6. Connect your key to QRIScloud

Creating a key on your computer does not tell QRIScloud about it. This step adds your **public** key to your QRIScloud account's list of accepted keys, then tests that the key works. Your private key never leaves your computer.

**Window: First-time QRIScloud setup, page "Connect your key to QRIScloud".**

1. If the page shows a **Passphrase of this key** box, type the passphrase of your existing key. Leave it empty only if that key has none. The box is not shown for a key you have just created.
2. Click **Connect to QRIScloud**.
3. If QRIScloud does not know your key yet, a small window titled **QRIScloud login** asks for your password. Type or paste your **QSAC**, the 6 words from [services.qriscloud.org.au/credential](https://services.qriscloud.org.au/credential), and click **OK**. It is not your university password and not the key passphrase. The QSAC goes straight to the login. The app does not save it or write it to the log.
4. Wait while the app registers the key and tests it. The box on the page lists each step.

**Expected result:** a green message says your key works on QRIScloud, and **Next** becomes available. If your key was already registered, no password is asked and the page says so.

The app asks for the password once per attempt. If the login is refused, check your username on the first page and your QSAC, and wait ten minutes before trying again: QRIScloud locks an account for a while after repeated failed logins. Registration appends to your `authorized_keys` file on QRIScloud, keeps the keys already there, and adds your key only once. [OpenSSH documents that file](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT).

### If the login keeps being refused

Do not keep retrying. Click **Copy my public key** and paste it into a message to UQ ITS (for a UQ RDM collection) or QRIScloud support, asking them to register it for your account. The public key is one long line beginning `ssh-ed25519`. Never send the private file.

Meanwhile, tick **Skip for now** to save your profile. Once support confirms the key is registered, select the profile and click **Test SSH**.

<!-- pagebreak -->

## 7. Save your profile

A **profile** saves connection settings so you do not have to retype them.

**Window: First-time QRIScloud setup, page "Setup finished".**

1. Read the summary. It lists the profile the app will save:

| Field | What you should see |
| --- | --- |
| Profile name | Your collection ID, for example `Q0101`. You can rename it later with **Edit…**. |
| Username | Your QRIScloud username that has collection access. |
| Host | `ssh1.qriscloud.org.au`. The app also tries ssh2 by itself. |
| Remote path | `/data/` followed by your Q number; for example `/data/Q0101`. |
| SSH key | Your private key file, without `.pub`. |
| rsync | `C:\msys64\usr\bin\rsync.exe` |

2. If a value is wrong, click **Back** and correct it.
3. Click **Save profile**.

**Expected result:** the setup window closes, your profile is selected at the top of the app, and the **QRIScloud** panel loads your collection. The app saves the settings, but does not save your QSAC or key passphrase.

### Adding another collection later

Run **First-time setup** again with the other collection ID: it reuses your key and connects without asking for your password. Or click **Profiles** → **New profile…** beside the Profile selector and fill in the same fields by hand. When you create a profile or click **Edit…**, the app fills an empty **SSH key path** from your other profiles. If you try to save a profile with no key, or with a key file that does not exist, the app warns you first.

### Where is the SSH executable field?

The profile form has a field for **rsync executable**, but no editable SSH executable field. The app automatically looks for `C:\msys64\usr\bin\ssh.exe`, then certain Git/OpenSSH installation paths. Keeping MSYS2 at its default location is the simplest setup.

<!-- pagebreak -->

## 8. Test SSH and browse your collection

Setup has already tested the login and loaded your collection. Use this step to check it, and whenever you want to test the connection again.

**Window: QRIS Rsync Manager.**

1. Select your profile and click **Test SSH**, at the right of the Profile box.
2. If you chose a key passphrase in step 5, the app asks for it. This is not your QSAC. The app keeps it only for the current session, so it asks again the next time you open the app. A key without a passphrase is never asked for one.
3. A green line under the progress bar should say **SSH test passed: QRIScloud accepted your key.** If it is red, read what it says; the details (log) open by themselves when they hold the reason. The line under the profile also turns green: **Last login to QRIScloud worked**, with your username. It shows the result of the last login, from **Test SSH** or from opening a QRIScloud folder.
4. In the **QRIScloud** panel, check that the path above the list shows your actual collection ID, such as `Q0101`. Click **Load**.

**Expected result:** the QRIScloud table shows items in your collection, or an empty listing if the collection is empty. A successful SSH test confirms login, but loading the collection is the separate check that your account can access its path.

The app tries the other direct host if the first one fails. It records a new server key automatically in its own per-user trust file. That is a first-use trust policy, not an independent fingerprint verification. Later connections reject an unexpected server-key change.

### Learn the browsers before transferring

1. In **Local**, click **Browse** to choose a Windows folder, or **Places** to jump to Desktop, Documents or a drive such as `L:`.
2. Double-click a folder in either table to open it. The arrow buttons go **Back**, **Forward** and **Up** to the parent folder; hold the mouse over a button to see its name. You can also click any folder in the path above the list. Click a column header to sort, and type in **Filter this folder** to show only matching names. To keep a folder handy, open it and choose **Places**, then **Add this folder to favourites**.
3. Use **Refresh** (the circular arrows) to request an up-to-date view. Revisiting a remote folder can show a cached listing until you refresh it.
4. Before any transfer, read the path above each list. They tell you which local and remote folders you are working with.
5. Next time you open the app, both panes open at the folders you last used with this profile, and the app lists your QRIScloud folder straight away (asking for the key passphrase first, if your key has one).

**Checkpoint:** you can see your intended remote destination. If it says permission denied or cannot find the collection, check the username and Q number with the person who invited you.

### Controls to leave alone during this practice

The current app also has **New folder**, **Rename**, **Move to…**, and **Delete** controls, plus the same actions on the right-click menu and keyboard shortcuts (F2, F6, F7, Del, Ctrl+X, Ctrl+C, Ctrl+V). They can change stored data. Dragging within a pane can move items after confirmation. Dragging to the other pane uploads or downloads, after you confirm it. Use the transfer buttons for this tutorial.

**Transfer scope** determines what a transfer copies:

- **Current folder:** the open folder, including its subfolders.
- **Selected items:** highlighted local files, or one highlighted local folder, for upload. For download, select files only. Selected remote folders are not supported; open the remote folder and use **Current folder** instead.

Button labels change with scope and selection. In this guide, use **Current folder** unless a step says otherwise.

<!-- pagebreak -->

## 9. Compare and upload one tiny test folder

Use a practice folder containing only a harmless text file. Do not start with your whole Documents folder or the real dataset.

**Window: File Explorer and Notepad.**

1. In Documents, create a folder called `QRIS practice upload`. If that name is already in use locally or in the remote destination, choose a fresh practice name and use it throughout these steps.
2. Open Notepad and type `This is my QRIScloud transfer test.`
3. Save it as `hello-qris.txt` inside that practice folder. Close Notepad.

**Window: QRIS Rsync Manager.**

4. In Local, click **Browse** and choose `QRIS practice upload`. You should see only `hello-qris.txt`.
5. In the QRIScloud panel, open the collection folder where you have permission to put this practice upload. Ask the collection owner if you are unsure. Keep that destination open; do not create a remote folder with the practice name first.
6. Set **Transfer scope** to **Current folder**.
7. Click **Preview upload**.
8. Read the confirmation. Check the source, destination, and the **Dry run / compare** mode. Click **Yes** only when those are right.
9. Wait for the comparison to finish. Its details (log) open by themselves. They should identify your practice folder/file as something that would be copied.

A **dry run** previews a transfer. It does not copy file data or change destination files. rsync compares file size and modification time by default; a preview is not a byte-by-byte proof that two files are identical.

**Checkpoint:** a green line under the progress bar says the dry run finished (exit code **0** in the details), and lists only the intended practice material. If it lists unexpected files, choose the correct local folder and compare again.

10. Click **Upload folder**. Review the confirmation again. Real transfers may update existing files with the same destination names. They do not delete extra destination files automatically.
11. Click **Yes** and wait. Watch the progress and Log. Do not close the app or let the computer sleep.
12. When a green line under the progress bar says the upload finished, click **Refresh** (the circular arrows) in the QRIScloud panel. Open the newly uploaded `QRIS practice upload` folder. Confirm that `hello-qris.txt` is there.

The upload also created a folder named `.qris-receipts` inside `QRIS practice upload`, both on your computer and on QRIScloud. It holds the receipt for this transfer. Step 11 explains how to read it.

**Folder address example only:** with a remote destination of `/data/Q0101`, this upload produces `/data/Q0101/QRIS practice upload/hello-qris.txt`. The app adds the local folder name under the destination. Use your real Q number.

For a small text file the transfer may finish too fast to show a useful speed or estimated time. The completion result and visible file matter more than the moving progress bar.

<!-- pagebreak -->

## 10. Download into a separate empty folder

Keep the uploaded practice folder open in the QRIScloud panel. Download into a fresh local folder so you can check the result without overwriting the original test file.

**Window: File Explorer.**

1. In Documents, create an empty folder named `QRIS practice download`. Use another unused name if it already exists.

**Window: QRIS Rsync Manager.**

2. In Local, click **Browse** and choose that new empty folder.
3. In the QRIScloud panel, check that you are **inside** `QRIS practice upload`, and can see `hello-qris.txt`. Do not leave the whole collection open for this download.
4. Set **Transfer scope** to **Current folder**.
5. Click **Preview download**. Review the source and destination, confirm the dry run, then read the details (log) that open when it finishes. They should propose downloading the one test file.
6. After a successful comparison, click **Download folder**. Check the confirmation and click **Yes**.
7. Wait for exit code **0**. Click Local **Refresh**. Open the download folder in File Explorer and double-click `hello-qris.txt`.

**Expected result:** Notepad displays the sentence you wrote. Your original upload folder still exists locally, and a second copy is in the download folder.

### Folder destinations at a glance

These examples use Alex and Q0101 only to show how names fit together.

```text
UPLOAD: the local folder name is included

Local open folder:
  C:\Users\Alex\Documents\QRIS practice upload
Remote open destination:
  /data/Q0101
Result:
  /data/Q0101/QRIS practice upload/hello-qris.txt

DOWNLOAD: the open remote folder's contents are copied

Remote open source:
  /data/Q0101/QRIS practice upload
Local open destination:
  C:\Users\Alex\Documents\QRIS practice download
Result:
  C:\Users\Alex\Documents\QRIS practice download\hello-qris.txt
```

To update the same uploaded dataset later, keep the remote **parent destination** open when uploading its local folder. If you open the already uploaded folder and upload the same named local folder again, you can create an unwanted nested folder.

For one-file downloads, select **Selected items**, highlight a remote file, then use the compare/download buttons whose labels include **selected files**. Files go into the displayed local folder. This also lets you retrieve an individual archive.

<!-- pagebreak -->

## 11. Before uploading a real dataset

Use **Preview upload**, read the confirmation, and check the expected folder destination before every new dataset. Keep source files unchanged during scanning, packaging, and transfer.

### Everyday transfers: Send and Get

Once a dataset is on QRIScloud, the three **Synchronise** buttons under the panes are the quickest way to keep it up to date. Each compares the open local folder with the open QRIScloud folder, then shows only the differences, ready to start. The two blue buttons name both folders, for example **Send Survey2024 → drone…** and **Get drone → Survey2024…**:

- **Send** ticks what is new or changed on this computer.
- **Get** ticks what is new or changed on QRIScloud. Files on tape are marked **On tape**. A purple banner counts them, with **Untick files on tape** to leave them out and **Recall them first…** to bring them back from tape before you download.
- **Synchronise both ways…** ticks both; the newer copy wins.

Nothing is ever deleted on either side. Each row's **Action** says what happens to it (**↑ Upload**, **↓ Download**, **? Check** or **Skip**); click it to change the direction. The **Show** buttons list just the uploads, downloads, files to check or files on tape. The blue button at the bottom right says what it will do, for example **Download 2 and upload 2**.

**Keeping raw data only on QRIScloud.** You can send a folder such as raw imagery, check that the green result line says it finished, then delete the folder on your computer to free space. Later comparisons count its archives at the top as "kept only on QRIScloud" and never download them unless you tick them. Do not put new files back into a folder with the same name: use a new folder name. Whenever a folder differs from its archive on QRIScloud, the archive row shows **? Check** and stays unticked: sending it replaces the archive with exactly the files now in the folder, so any archived file you deleted here is lost from QRIScloud. To send it anyway you must type `REPLACE`. If you use **Upload folder** or drag the folder across instead, the app checks first: when the packed copy on QRIScloud differs from your folder, it sends nothing and offers **Compare first…**.

**Getting files back from an archive.** In the QRIScloud pane, right-click a `.tar` file and choose **Get files from this archive…**, or double-click it. A window lists every file inside. Type part of a name to find files, tick the ones you need (or **Tick all** to unpack everything), then click the blue button. Only the ticked files are sent, into the folder open on the left. If the archive is on tape, the app offers to recall it first. Files you already have are skipped, and a different file with the same name is never replaced. Synchronise remembers which files came from an archive, so it does not send them back to QRIScloud unless you change them.

### Automatic packaging for folders of many files

An **archive** bundles many files into one file. This app uses uncompressed `.tar` archives: they group files without trying to make the data smaller. Fewer separate files can be easier for research storage to handle.

When you upload the current folder, or one selected local folder, the app checks each folder independently. A folder qualifies for packaging if more than **50** of the regular files **directly inside it** are the same type, such as 51 `.png` tiles. Size alone does not qualify a folder, so a few very large files, such as GeoTIFF rasters or videos, upload as ordinary files. Files inside subfolders are checked in those subfolders, rather than added to the parent's direct count.

In a qualifying folder, every file of the qualifying type goes into one archive, together with files that share their names, such as `.xmp` sidecars or the `.shx`, `.dbf` and `.prj` parts of a shapefile. Other files stay separate and upload as individual files.

**Illustrative example:** a folder named `Dive photos` with 300 JPEG photos produces `Dive photos_jpg.tar` and `Dive photos_jpg.tar.inventory.txt`. The `_jpg` in the name tells you the archive holds the photos, not the whole folder. If that folder also held 80 `.json` files, they would go into the same archive, named `Dive photos_jpg_json.tar`. The inventory is a readable list of filenames, sizes, and modification times. Use the actual names shown in the app's archive plan; long or unusual folder names can be adjusted. If a folder's archive would be larger than 50 GB, the app splits it into numbered parts, such as `Dive photos_jpg.part01.tar` and `Dive photos_jpg.part02.tar`, and each part gets its own inventory.

1. Read the proposed archive list in the confirmation before agreeing.
2. Check the temporary space. Archives are built on the same drive as the source folder, one batch at a time (up to 20 GB, or one bigger archive part), and each batch is deleted before the next. 5 GB is always left free for other people using the drive; an archive too big for the free space is skipped and listed in the Log. A TAR is not a compressed space-saving backup.
3. Leave the source data alone until the operation completes.
4. After upload, expect the TAR and inventory on QRIScloud rather than separate copies of those archived originals. The source files on your computer remain unchanged.

The comparison reports planned archives without building the large TAR files. It compares the loose files, then describes the archive payload the real upload will create. A real packaged upload refreshes generated archives and inventories; it is not necessarily a quick upload of only the changed file.

Successful or cancelled operations remove the temporary files. If a batch still fails after the automatic retries, that batch's temporary archives are deleted as well; earlier batches are already on QRIScloud, and **Send** sends the rest later. If someone changes files in a folder during the upload, that folder is skipped and listed in the Log, and the rest carries on: run **Send** later to send it. Do not remove it while an operation is active. Existing loose copies on QRIScloud are not automatically deleted when you later upload an archive.

Selecting individual local files uploads those selected files without automatic packaging. That is useful when you intentionally need a few separate files, but does not solve storage file-count limits for a large dataset.

### Transfer receipts

Every upload or download that copies at least one file writes a **receipt**. It is your record of what was transferred, when, and to where, so you can tell which folders have been synced and which have not.

A receipt is two files with the same name, for example `20261111T052430Z_upload.json` and `20261111T052430Z_upload.md5`. The name starts with the date and time in UTC. Receipts are never overwritten, so each transfer adds a new one.

- **Where:** in a `.qris-receipts` folder inside the folder you transferred. An upload keeps one copy on your computer and one on QRIScloud. A download keeps its receipt on your computer only, inside the download folder.
- **What it lists:** each transferred file with its size, modification time, and **MD5 checksum**, a fingerprint of the file's exact contents. rsync computes it while sending the file, so writing the receipt adds no extra reading time. For a packaged upload, it lists the `.tar` and inventory files that were sent.
- **Not listed:** files that were already up to date were not transferred, so they are not in the new receipt. A transfer that copied nothing writes no receipt.
- **Interrupted transfers:** a receipt ending in `_incomplete` is kept on your computer only. It shows what was sent before the problem.

The app never copies `.qris-receipts` folders as ordinary data, and **Synchronise** ignores them. Leave them in place.

To check later that the files on QRIScloud still match, someone with command-line access to QRIScloud or an HPC system can open the transferred folder and run `md5sum -c .qris-receipts/<receipt name>.md5`. Each file should report `OK`. (Receipts from before v1.3.4 end in `.sha256`; use `sha256sum -c` for those.) This reads every listed file, so it can take a while for large datasets.

### Getting files out of an archive

Download the `.tar` to your workstation first. In File Explorer, use an extraction option if available, or ask IT for an approved TAR extraction tool. Extract into a separate local folder with enough disk space. The app does not automatically unpack a download. QRIScloud advises against unpacking archives into the collection itself. [Official collection guidance](https://www.qriscloud.org.au/support/qriscloud-documentation/93-using-qrisdata-collections).

<!-- pagebreak -->

## 12. Organise files and copy between collections

Try these only after the practice transfers work, and practise on your own test folder first. They change stored data.

### Organise files and folders

Each pane works like a WinSCP file panel. Right-click an item, or click in the file list and use the keyboard:

| Action and key | What it does |
| --- | --- |
| **Open** (Enter) / **Up** (Backspace) | Open the selected folder, or go to the parent folder. |
| **Refresh** (F5) | Reload the folder listing. |
| **New folder…** (F7) | Create a folder in the folder you have open. |
| **Rename…** (F2) | Change the selected item's name. It stays in the same folder. |
| **Move to…** (F6) | Choose a destination folder for the selected items. |
| **Cut**, then **Paste here** (Ctrl+X, Ctrl+V) | Cut items, open another folder in the same pane, then paste to move them there. |
| **Copy**, then **Paste here** (Ctrl+C, Ctrl+V) | Copy items, open another folder, then paste a copy there. In the other pane this uploads or downloads them. |
| **Copy to…** | Choose a destination folder for a copy of the selected items. |
| **Copy path** (Ctrl+Shift+C) | Copy the selected item's path, or the open folder's path, to the clipboard. |
| **Delete…** (Del) | Local items go to the Recycle Bin. Remote items are deleted permanently after you type `DELETE`. |

You can also drag selected items onto a folder in the same pane. In a QRIScloud pane, drop them on the `..` row to move them up one level. Every move shows the exact source and destination and asks you to confirm. Moves and copies inside a pane never overwrite anything.

Dragging items onto the other pane uploads or downloads them, like the transfer buttons. You can also drag files from File Explorer onto the QRIScloud pane. The app always asks before it sends anything, and a file with the same name at the destination may be updated. Take one folder at a time, or any number of files.

### Copy between two collections

If your account can access two collections, you can copy data from one to the other without downloading it.

1. Set **Mode** to **Collection ↔ Collection**. The Local pane becomes a second QRIScloud browser.
2. In each pane, pick a collection from the **Collection** dropdown, or type a path and click **Load**, then open the folder you want. The two panes must show different collections. The collection open in one pane is greyed out in the other.
3. Choose **Current folder** or **Selected items** in **Transfer scope**.
4. Click **Compare left folder → right**, or **Compare right folder → left** for the other direction. With **Selected items** the buttons read **Compare selected → right** and **→ left**. Read the confirmation, which shows each source and where it will land. Click **Yes** and read the Log.
5. When the comparison looks right, click the matching **Copy** button, such as **Copy left folder → right**, and confirm.

**Folder address example only:** copying the folder `/data/Q0101/Survey 2025` into an open `/data/Q0202` produces `/data/Q0202/Survey 2025`.

The copy runs on the QRIScloud server, so your network speed does not matter. It never deletes or moves anything, but files with the same name at the destination may be updated. Files on tape are recalled as they are read, so a large copy can be slow; recall them first from the **Tape status and recall** menu under the QRIScloud pane. Collection copies do not write receipts. Set **Mode** back to **Local ↔ QRIScloud** for uploads and downloads.

<!-- pagebreak -->

## 13. Troubleshooting checkpoints

Start with the coloured line under the progress bar: it says what happened and has a button for the next step (for example **Run again**, which continues where the transfer stopped). For details, click **Show details (log)** and read the **first specific error** there as well as the final exit code. A nonzero exit code means an error or cancellation; do not assume a partly visible file is a complete transfer.

### Installation and key setup

| What you see | What to check or do |
| --- | --- |
| Setup shows **Install the transfer tools** | rsync or SSH was not found. Follow steps 3 and 4, or ask IT on a shared computer, then click **Check again**. |
| `pacman` is not recognised | Open **MSYS2 MSYS**, not another terminal. Run the package command there. |
| MSYS2 update closes the terminal | Reopen **MSYS2 MSYS** and run `pacman -Syu` again before installing packages. |
| `Permission denied` during package installation | The MSYS2 installation may be shared or protected. Ask IT to update/install the packages. |
| Package download or signature error | Check internet access and consult [MSYS2's updating page](https://www.msys2.org/docs/updating/). Ask IT if it persists; do not disable signature checks. |
| "A key file exists" or "Check needed" on the key page | The app never overwrites a key. Use the existing pair if you know its passphrase, pick another key, or ask for help. |
| "That is not the passphrase of this key" | The passphrase is checked on your computer before any login. Retype it. A forgotten passphrase cannot be recovered. |
| "QRIScloud did not accept the login" | Check the username on the first setup page and your QSAC (the 6 words from [services.qriscloud.org.au/credential](https://services.qriscloud.org.au/credential)), not your university password or key passphrase. Wait ten minutes before trying again. If it persists, see step 6 for sending your public key to support. |
| "Could not reach QRIScloud" | Check the internet connection and any VPN your network needs, then click **Connect to QRIScloud** again. |
| The password window did not appear | It can open behind other windows. Look for **QRIScloud login** on the taskbar. |

### Connecting and transferring

| What you see | What to check or do |
| --- | --- |
| `Permission denied (publickey)` | Check the exact UQ identity, private key path, and registration of its matching `.pub` key. |
| "Wrong passphrase" or unable to load key | Use the private file without `.pub`. The passphrase is checked on your computer before any login, and your QSAC is not it. A forgotten passphrase cannot be recovered: open **First-time setup** and click **Make a new key instead** on the SSH key page. The old key files are kept. |
| SSH test succeeds, but collection access fails | Check the Q number and `/data/Qnnnn` path. Ask the owner to confirm access for that exact identity. |
| Browsing works, but upload is denied | You may have read-only access. Ask the owner to confirm write permission. |
| Timeout, hostname cannot be resolved, or connection refused | Check internet access and the host spelling. The app can fall back between ssh1 and ssh2. Ask IT about outbound SSH on port 22 or required network access. |
| Server key changed / host identification warning | Stop and ask IT or QRIScloud to verify the change. Do not erase trust files or disable the check to make it go away. |
| Transfer button is disabled | Wait for the active operation to finish. For **Selected items**, select supported items in the correct pane. |
| Files appear in the wrong folder | Check both Path boxes and the upload/download examples in step 10 before repeating the transfer. |
| Log says an archive was skipped for lack of space | Archives are built on the source drive, one at a time, and parts can be up to 50 GB. Free some space on that drive, then run **Send** to send what was skipped. |
| Backing up a large shared workspace | Upload one top-level folder at a time. To resume or refresh it later, use **Send**, which skips archives already up to date. |
| Upload reports quota or too many files | Contact the collection owner/support. Group suitable files into archives; do not delete shared files to make room without agreement. |
| Log warns that the receipt could not be saved or uploaded | The transfer itself still completed. Check that you can write to the local folder. Any copy reported as saved is still valid. |
| Download waits a long time or reports I/O errors | Some data may need retrieval from tape. Files on tape show in blue-grey, typed **File on tape**, and the app offers to recall them when you start a download. Select the files or folder, then choose **Tape status and recall → Check tape status…** under the QRIScloud pane. It shows what is on tape and offers to recall it; recalling does not download. Contact support for persistent delays. |

**Need to stop?** Click **Stop** and wait for cancellation to finish. Source files remain; partial destination files can remain too. Compare the same source/destination again before retrying. Packaged uploads can retry interrupted connections automatically; authentication failures need correction rather than repeated retries.

<!-- pagebreak -->

## Getting help and keeping this guide

### Find the saved log

**Window: File Explorer.** Click its address bar, paste this, and press Enter:

```text
%APPDATA%\QRISRsyncManager\logs
```

Choose the log from the failed operation. The details (log) also show the saved log path. For UQ RDM collection issues, contact **UQ ITS** first; other SSH-service issues can go to [QRIScloud support](https://qriscloud.zendesk.com/hc/en-us/requests/new). Official [UQ RDM support guidance](https://www.qriscloud.org.au/support/qriscloud-documentation/93-using-qrisdata-collections) explains this route.

Include your app version, username, Q number, operation, exact error, and relevant log. Review logs before sharing because paths and filenames can identify research material. Never include your private key, QSAC, or key passphrase.

For questions about the app itself, ask the person who manages the app for your team. The latest app and the latest copy of this guide are always in the shared folder.

### A short checklist for your next transfer

1. Select the correct profile and check the local and remote paths.
2. Choose **Current folder** or a supported selection.
3. Run the compare button for the direction you intend.
4. Read the confirmation, including archive and space notices.
5. Start the real transfer and check that it finishes with exit code **0**.
6. Refresh the destination and check the expected result.
7. If you need a record of the transfer, find its receipt in the `.qris-receipts` folder.

### Verified sources and scope

Links in the PDF are clickable. Installation and account instructions were checked against these official sources on **12 October 2026**:

- [MSYS2 installation](https://www.msys2.org/) and [updating](https://www.msys2.org/docs/updating/) for installer and restart instructions.
- MSYS2's [rsync package](https://packages.msys2.org/packages/rsync) and [OpenSSH package](https://packages.msys2.org/packages/openssh) for tool names and installation.
- [QRIScloud UQ RDM collection guide](https://www.qriscloud.org.au/support/qriscloud-documentation/93-using-qrisdata-collections) for account identity, SSH access, storage behavior, and support.
- [Microsoft OpenSSH key management](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement) for key-pair and passphrase guidance.
- [OpenSSH authorized-key documentation](https://man.openbsd.org/sshd.8#AUTHORIZED_KEYS_FILE_FORMAT) for public-key registration on the server.

App labels, profile fields, folder destinations, archive behavior, transfer receipts, file organising, and collection copies were checked against the repository's README and implementation. The setup steps were checked against **v1.4.0**. On 18 December 2026, QRIScloud's SSH hosts offered password login, which the app uses once to register the public key. A full registration with a QSAC was run with the app that day.

The guide uses text path diagrams rather than simulated app screenshots. The editable source is `WINDOWS_BEGINNER_TUTORIAL.md` in the repository; the printable guide is built with `packaging/build_tutorial_pdf.py`.
