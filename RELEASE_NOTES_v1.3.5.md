# QRIS Rsync Manager v1.3.5

## Fixed

- **Compare and Synchronise no longer stop on Mac "Icon" files.** Folders
  copied from a Mac can hold Finder's hidden `Icon` file, whose name ends in a
  carriage return. QRIScloud's file list was split at that character, so the
  comparison stopped with "Remote manifest contained N malformed line(s)".
- Names with characters Windows does not allow (such as that carriage return)
  now match between the two sides: MSYS2 rsync stores them on Windows with a
  substitute character, and the app now maps QRIScloud names the same way.
- File lists handed to rsync are now NUL-separated (`--from0`), so these names
  survive selected-file transfers and Synchronise.
- Receipts no longer report such files as "could not be hashed".

## Changed

- **A batch that fails to upload is now deleted as well.** Before, its
  archives were kept in a hidden folder beside the source, but nothing reused
  them: Synchronise builds them again. On a shared drive this left up to
  20-50 GB that nobody could see. The log now says the batch did not upload
  and to run Synchronise later.
- The progress bar now also follows archive building ("Building x.tar: 40%")
  and the receipt file checks. Before, it stayed at 0% during these steps,
  which can take many minutes on a large Synchronise or packaged upload.
