"""
File modes on DSM shares.

Shared folders usually carry an ACL that their subfolders and files inherit
(who may read and write: the package, the admins, other users). A chmod on
such a file or folder switches it to "Linux mode": the ACL is gone and only
its owner may write there. A folder created that way by iCloud Photo Sync
left iCloud Sync unable to save new photos in it.

So permissions are only ever added where a Linux-mode share lacks them (for
File Station to show the files), never set on ACL items. Through the ACL
they read as 777 to the package user (0 to root), so the check leaves them
alone.
"""
import os
import stat


def ensure_readable(path, folder=False):
    """Make path readable (folders also enterable) for everyone if a
    Linux-mode share left it without; ACL items stay untouched."""
    need = 0o555 if folder else 0o444
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
        if mode and mode & need != need:
            os.chmod(path, mode | need)
    except OSError:
        pass
