"""
Compares files on the NAS with photos in iCloud by content.

Apple's checksum of an original (fileChecksum, 21 bytes in Base64) is the byte
0x01 and the SHA-1 of a fixed prefix plus the file. It can therefore be
calculated from a local file, without a download. Only used if a name is
taken: that needs the whole file to be read.
"""
import base64
import binascii
import hashlib
import os
import stat

import path_guard

_PREFIX = b"com.apple.XattrObjectSalt\0com.apple.DataObjectSalt\0"


def same_content(root, path, checksum, size):
    """True if the file at `path` is, byte for byte, the original with this
    iCloud checksum and size.

    False in every doubtful case (other kind of checksum, link, unreadable
    file): the photo is then treated as a different one.
    """
    try:
        wanted = base64.b64decode(checksum or "", validate=True)
    except (binascii.Error, ValueError):
        return False
    if len(wanted) != 21 or wanted[0] != 1 or not size:
        return False
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return False
        path_guard.check(root, path)
        digest = hashlib.sha1(_PREFIX)
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                digest.update(block)
    except OSError:
        return False
    return digest.digest() == wanted[1:]
