# QRIS Rsync Manager v1.3.7

## Changed

- **Archives of many small files build faster from hard disks and shared
  drives.** Building an archive opens one file at a time, and on these drives
  opening a small file takes far longer than reading it. Before each step of
  the build, the app now reads that step's small files (up to 2 MB each) with
  eight readers at once, so the build finds them already in memory.
  Measured with the real archive builder on two USB hard disks, builds were
  1.3 and 2 times faster. The gain depends on the drive. Large files are not
  read ahead, and the archives are byte-for-byte the same as before.
