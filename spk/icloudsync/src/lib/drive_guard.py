"""
Drive guard — signs of ransomware in files about to be synced.

Encrypting malware leaves files whose content no longer matches their
type: a .jpg that does not start like a JPEG, a .docx that is no ZIP.
It often renames files to extensions like .locked and drops ransom notes
into every folder. A sync run checks the files it is about to send on
(NAS -> iCloud) or to put on the NAS (iCloud -> NAS); a few hits stop
the sync until the user has looked (drive_engine / drive_local).
"""
import os
import re

# Hits in one run that stop the sync. A single odd file (a .jpg that is
# really a PNG) must not; an encrypted folder trips it at once.
SUSPECT_LIMIT = 3

_ZIP = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_OLE = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)
# extension -> accepted starts of the file (offset 0)
_MAGIC = {
    "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "gif": (b"GIF87a", b"GIF89a"),
    "pdf": (b"%PDF",),
    "tif": (b"II*\x00", b"MM\x00*"), "tiff": (b"II*\x00", b"MM\x00*"),
    "bmp": (b"BM",),
    "rtf": (b"{\\rtf",),
    "zip": _ZIP, "docx": _ZIP, "xlsx": _ZIP, "pptx": _ZIP, "odt": _ZIP, "ods": _ZIP,
    "odp": _ZIP, "epub": _ZIP, "pages": _ZIP, "numbers": _ZIP, "apk": _ZIP, "ipa": _ZIP,
    "doc": _OLE, "xls": _OLE, "ppt": _OLE, "msg": _OLE,
    "7z": (b"7z\xbc\xaf\x27\x1c",),
    "rar": (b"Rar!\x1a\x07",),
    "gz": (b"\x1f\x8b",),
    "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"),
    "flac": (b"fLaC",),
    "ogg": (b"OggS",),
    "wav": (b"RIFF",), "avi": (b"RIFF",), "webp": (b"RIFF",),
    "psd": (b"8BPS",),
    "sqlite": (b"SQLite format 3\x00",),
}
# ISO media files carry "ftyp" at offset 4
_FTYP = {"heic", "heif", "mov", "mp4", "m4a", "m4v", "3gp", "avif", "cr3"}

# Extensions ransomware gives encrypted files
_RANSOM_EXT = re.compile(
    r"\.(locked|lock|encrypted|enc|crypt|crypted|cry|crypz|cerber\d?|locky|zepto|odin|"
    r"wncry|wnry|wcry|ryk|conti|lockbit|deadbolt|ech0raix|encrypt|ransom|pays|aes256)$", re.I)
# Ransom notes dropped into every folder
_RANSOM_NOTE = re.compile(
    r"^(?:_?readme|how[_ -]?to|help|restore|recover|decrypt|!!!)[^/]*"
    r"(?:decrypt|recover|restore|ransom|files|unlock)[^/]*\.(?:txt|html?|hta|url)$", re.I)


def suspicious(path, name=None):
    """A reason string if this file looks encrypted by ransomware, else None."""
    name = name or os.path.basename(path)
    if _RANSOM_EXT.search(name):
        return "ransomware extension"
    if _RANSOM_NOTE.match(name):
        return "ransom note"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in _MAGIC and ext not in _FTYP:
        return None
    try:
        if os.path.getsize(path) < 16:
            return None  # empty or tiny: nothing to judge
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return None
    if ext in _FTYP:
        return None if head[4:8] == b"ftyp" else "content does not match .%s" % ext
    return None if head.startswith(_MAGIC[ext]) else "content does not match .%s" % ext
