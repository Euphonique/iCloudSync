"""
Path guard — keeps the sync inside its target folder.

The target folder is checked when it is chosen and at every sync. Its
subfolders were not: a symbolic link put there by a user would lead the sync,
which may write to the folders of all users, into somebody else's files.
So every path below a target folder is checked right before it is used.

What remains: whoever swaps a folder for a link in the instant between the
check and the use is not noticed.
"""
import errno
import os


class UnsafePath(OSError, ValueError):
    """The path leads out of its folder through a symbolic link.

    Both an OSError and a ValueError, because the callers treat a file they
    cannot reach as failed and go on with the next one.
    """

    def __init__(self, path):
        super().__init__(errno.ELOOP, "Symbolic link leads out of the target folder", path)


def inside(root, path):
    """True if `path`, with all links resolved, is `root` or below it."""
    root, path = os.path.realpath(root), os.path.realpath(path)
    return path == root or path.startswith(root.rstrip("/") + "/")


def check_parent(root, path):
    """Return `path` if the folder it is in lies inside `root`. The last part
    may be a link: renaming or removing it only affects the link itself."""
    if not inside(root, os.path.dirname(path)):
        raise UnsafePath(path)
    return path


def check(root, path):
    """Return `path` if it may be read or written: check_parent, and the file
    itself is not a link either."""
    check_parent(root, path)
    if os.path.islink(path):
        raise UnsafePath(path)
    return path


def drop_link(path):
    """Remove `path` if it is a link. For the app's own working files, whose
    names can be guessed: opening them would write to the link's target."""
    if os.path.islink(path):
        os.remove(path)
