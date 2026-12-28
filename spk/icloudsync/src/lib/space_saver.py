"""
Space Saver — lets files with the same content share their space on the drive.

Runs at the end of a photo sync if the account's option "save_space" is on.
The copies are found without reading any file: photos another account of this
app (or this one) has saved as well have the same checksum in the sync
databases. That is only a hint, what the files contain is compared below.

The work is done by the kernel (FIDEDUPERANGE, on Btrfs and XFS): it locks both
files, compares them byte for byte and shares only what is equal. Both stay
files of their own with their own name, date and rights. No file is deleted,
replaced or written, and it needs no root rights.

Only files of this account are changed to use the other file's space, so every
user decides about the own files only. The other file is just read.

What was done is remembered per file in the sync database, so a file is only
compared again if it was replaced.
"""
import collections
import errno
import fcntl
import logging
import os
import stat
import struct
import time

import config_manager
import path_guard
import sync_manifest

LOGGER = logging.getLogger("space_saver")

# Instead of an album name while this runs; iCloudSync.js shows a text for it
PROGRESS = "@save_space"

FILE_SYSTEMS = ("btrfs", "xfs")
MAX_SECONDS = 1800   # per run, the next one goes on from there
MIN_SIZE = 4096      # smaller files share nothing
CHUNK = 16 << 20     # what the kernel compares at once

_FIDEDUPERANGE = 0xC0189436
_FS_IOC_FIEMAP = 0xC020660B
_MAX_EXTENTS = 2000
# The file system, or this pair of folders, cannot do it
_UNSUPPORTED = (errno.EXDEV, errno.EOPNOTSUPP, errno.ENOTTY, errno.ENOSYS)


class Stopped(Exception):
    """The sync was stopped, or the time is up."""


class _Unsupported(Exception):
    """These two folders cannot share space."""


def supported(path):
    """Can files at `path` share space, judging by the file system?"""
    from sync_engine import _get_mount_info
    return bool(path) and _get_mount_info(path)[1] in FILE_SYSTEMS


def _extents(fd):
    """Where the file lies on the drive, None if unknown."""
    size = struct.calcsize("=QQQQQLLLL")
    buf = bytearray(struct.pack("=QQLLLL", 0, 2 ** 64 - 1, 1, 0, _MAX_EXTENTS, 0) + bytes(size * _MAX_EXTENTS))
    try:
        fcntl.ioctl(fd, _FS_IOC_FIEMAP, buf)
    except OSError:
        return None
    count = struct.unpack_from("=L", buf, 20)[0]
    if not count or count == _MAX_EXTENTS:
        return None
    return [struct.unpack_from("=QQQ", buf, 32 + size * i) for i in range(count)]


def _share(source, target, size, check):
    """Let the open file `target` use the space of `source`. Returns "shared",
    "already" or "different"; raises OSError."""
    where = _extents(source)
    if where and where == _extents(target):
        return "already"
    done = 0
    while done < size:
        check()
        length = min(CHUNK, size - done)
        # The kernel reads page by page to compare, which is slow on hard
        # disks. Read before in one go, the pages are then in memory.
        if os.pread(source, length, done) != os.pread(target, length, done):
            return "different"
        request = bytearray(struct.pack("=QQHHL", done, length, 1, 0, 0)
                            + struct.pack("=qQQiL", target, done, 0, 0, 0))
        fcntl.ioctl(source, _FIDEDUPERANGE, request)
        _, _, count, status, _ = struct.unpack_from("=qQQiL", request, 24)
        if status == 1:
            return "different"
        if status < 0:  # errors about the target are only reported here
            raise OSError(-status, os.strerror(-status))
        if not count:
            raise OSError(errno.EIO, "No progress")
        done += count
    return "shared"


def _open(root, path, mode=os.O_RDONLY):
    """The file at `path`, only if it is a real file inside `root`."""
    path_guard.check(root, path)
    fd = os.open(path, mode | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "Not a file", path)
    return fd


class _Run:
    def __init__(self, account_id, root, stopped):
        self.account_id, self.root = account_id, root
        self.stopped = stopped
        self.end = time.monotonic() + MAX_SECONDS
        self.unsupported = set()  # folders this one cannot share space with
        self.count = collections.Counter()
        # Old kernels (DSM: 4.4) only change a file that is open for writing.
        # Otherwise it is only opened for reading: closing a file that was
        # open for writing makes photo apps look at it again.
        self.write = False

    def check(self):
        if self.stopped() or time.monotonic() > self.end:
            raise Stopped()

    def share(self, target, info, source_root, source):
        """True: they share their space. False: they never will.
        None: not now, for example because the source cannot be read."""
        try:
            fd = _open(source_root, source)
        except OSError as e:
            LOGGER.debug("Not readable: %s: %s", source, e)
            return None
        try:
            other = os.fstat(fd)
            if other.st_size != info.st_size:
                return False
            if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
                return True  # hard link
            result = self.kernel(fd, target, info.st_size)
        except OSError as e:
            if e.errno in _UNSUPPORTED:
                LOGGER.info("The files cannot share space with those in %s: %s", source_root, e)
                self.unsupported.add(source_root)
                raise _Unsupported()
            self.count["failed"] += 1
            LOGGER.debug("Could not share space with %s: %s", source, e)
            return False if e.errno in (errno.EINVAL, errno.EPERM) else None
        finally:
            os.close(fd)
        self.count[result] += 1
        if result == "shared":
            self.count["bytes"] += info.st_size
        return result != "different"

    def kernel(self, source, target, size):
        """_share, for old kernels with the target open for writing."""
        if not self.write:
            try:
                return _share(source, target, size, self.check)
            except OSError as e:
                if e.errno not in (errno.EINVAL, errno.EPERM):
                    raise
        # The same file, also if the path leads to another one by now
        target = os.open("/proc/self/fd/%d" % target, os.O_RDWR)
        try:
            result = _share(source, target, size, self.check)
            self.write = True
            return result
        finally:
            os.close(target)

    def file(self, path, others, done):
        """others: [(root, path)], best first. done: (inode, mtime, path of the
        other file) of the last comparison, or None."""
        others = [o for o in others if o[0] not in self.unsupported]
        if not others:
            return
        name = others[0][1]
        try:
            info = os.lstat(path)
            if info.st_size < MIN_SIZE or done == (info.st_ino, info.st_mtime_ns, name):
                return
            target = _open(self.root, path)
        except OSError as e:
            LOGGER.debug("Not readable: %s: %s", path, e)
            return
        results = []
        try:
            info = os.fstat(target)
            for root, other in others:
                results.append(self.share(target, info, root, other))
                if results[-1]:
                    break
        except _Unsupported:
            return  # not remembered: the folders may change
        finally:
            os.close(target)
        if results[-1] or None not in results:
            sync_manifest.space_mark(self.account_id, path, info.st_ino, info.st_mtime_ns, name)


def after_sync(account_id, target_dir, stopped=lambda: False):
    if not supported(target_dir):
        LOGGER.info("No space can be saved: the file system of %s cannot do it", target_dir)
        return
    files = sync_manifest.space_files(account_id)  # path -> (checksum, done)
    copies = collections.defaultdict(list)  # checksum -> [(own, path, root)]
    wanted = {f[0] for f in files.values()}
    for acc in config_manager.get_accounts():
        other = acc["id"]
        if other == account_id:
            rows, root = files, target_dir
        elif sync_manifest.exists(other):
            rows, root = sync_manifest.space_files(other), config_manager.get_sync_config(other).get("target_dir")
        else:
            continue
        for path, (checksum, _) in rows.items():
            if root and checksum in wanted:
                copies[checksum].append((other == account_id, path, root))
    run = _Run(account_id, target_dir, stopped)
    ended = ""
    try:
        for path, (checksum, done) in sorted(files.items()):
            run.check()
            run.file(path, [(root, p) for _, p, root in sorted(copies[checksum]) if p != path], done)
    except Stopped:
        ended = ", not finished, the next sync goes on"
    count = run.count
    if count["shared"] or count["failed"] or ended:
        LOGGER.info("Save space: %d file(s) with %.1f GB now share their space, %d did already, "
                    "%d different, %d failed%s", count["shared"], count["bytes"] / 1e9, count["already"],
                    count["different"], count["failed"], ended)
