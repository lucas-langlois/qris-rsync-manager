# QRIS Rsync Manager v1.3.6

## Fixed

- **Uploads with automatic archives no longer sit on "sending incremental file
  list".** The first step sends the files that are not archived. rsync was
  left to walk the whole folder for this, including every file that goes into
  an archive, and on Windows it opens each file it looks at. On a USB hard
  disk that was 50-100 files a second: about 35 minutes of silence for a
  folder with 146,000 archived files and 713 others.
  The app now gives rsync an exact list of the folders and non-archived files
  from its own scan. On that folder the step now starts sending within
  seconds.

## Changed

- A folder that cannot be read while this list is made is named in the log,
  and the upload ends with rsync code 23 ("some files could not be read"),
  as rsync itself reported it before. The archives are still uploaded.
- Folders with few or no archived files upload as before; this change does
  not make them faster.
