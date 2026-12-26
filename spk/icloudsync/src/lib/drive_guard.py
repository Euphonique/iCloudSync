"""
Drive guard — signs of ransomware in files about to be synced.

Encrypting malware leaves files whose content no longer matches their
type: a .jpg that does not start like a JPEG, a .docx that is no ZIP.
It often renames files to extensions like .locked and drops ransom notes
into every folder. A sync run checks the files it is about to send on
(NAS -> iCloud) or to put on the NAS (iCloud -> NAS); a few hits stop
the sync until the user has looked (drive_engine / drive_local).
"""
import codecs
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
# Extensions programs use too: lock files of package managers (yarn.lock,
# Cargo.lock, flake.lock …) and Tcl encoding tables (cp1252.enc). Under
# these names only content that is not readable text counts (#16)
_SHARED_EXT = {"lock", "enc"}
# Image extensions: any image format counts, programs save a WebP or PNG
# under .jpg (#16)
_IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "tif", "tiff", "bmp", "webp", "heic", "heif", "avif"}
_IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"II*\x00", b"MM\x00*", b"BM")
# Ransom notes dropped into every folder
_RANSOM_NOTE = re.compile(
    r"^(?:_?readme|how[_ -]?to|help|restore|recover|decrypt|!!!)[^/]*"
    r"(?:decrypt|recover|restore|ransom|files|unlock)[^/]*\.(?:txt|html?|hta|url)$", re.I)


def suspicious(path, name=None):
    """A reason string if this file looks encrypted by ransomware, else None."""
    name = name or os.path.basename(path)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if _RANSOM_EXT.search(name):
        if ext in _SHARED_EXT and _readable_text(path):
            return None
        return "ransomware extension"
    if _RANSOM_NOTE.match(name):
        return "ransom note"
    if ext not in _MAGIC and ext not in _FTYP:
        return None
    try:
        if os.path.getsize(path) < 16:
            return None  # empty or tiny: nothing to judge
        with open(path, "rb") as f:
            head = f.read(1024)
    except OSError:
        return None
    if _matches(ext, head):
        return None
    if ext == "pdf" and _readable_text(path):
        return None  # e.g. an XML file saved as .pdf (#16)
    return "content does not match .%s" % ext


_BLOCK = 1024


def _readable_text(path):
    """Empty, or the first and last KB are UTF-8 text without control
    characters. Stricter than _texty: for names ransomware also uses, the
    content is all there is to go by. A character cut at the edge of a
    block is allowed."""
    try:
        size = os.path.getsize(path)
        if size == 0:
            return True
        with open(path, "rb") as f:
            first = f.read(_BLOCK)
            f.seek(max(0, size - _BLOCK))
            last = f.read(_BLOCK)
    except OSError:
        return False
    whole = size <= _BLOCK
    if first.startswith(codecs.BOM_UTF8):
        first = first[3:]
    return _utf8_text(first, cut_end=not whole) and (whole or _utf8_text(last, cut_start=True))


def _utf8_text(block, cut_start=False, cut_end=False):
    if cut_start:
        n = 0
        while n < 3 and n < len(block) and 0x80 <= block[n] <= 0xBF:
            n += 1  # continuation bytes of a character cut off in front
        block = block[n:]
    try:
        # final=False lets a character cut off at the end pass
        text = codecs.getincrementaldecoder("utf-8")().decode(block, final=not cut_end)
    except UnicodeDecodeError:
        return False
    return all(c in "\t\n\r" or not (ord(c) < 32 or ord(c) == 127) for c in text)


# First atoms of QuickTime/MP4 files: "ftyp" in modern ones, older
# QuickTime files start with any of the others
_ATOMS = {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot", b"uuid"}


def _texty(head):
    """Readable text (HTML, XML, CSV …) — encrypted data never is."""
    sample = head[:64]
    return bool(sample) and all(b >= 32 or b in (9, 10, 13) for b in sample.replace(b"\xef\xbb\xbf", b""))


def _matches(ext, head):
    """Does the start of the file fit its type? Lenient where programs
    legitimately save other formats under an extension (Word writes RTF or
    HTML as .doc, Excel CSV/XML as .xls)."""
    if ext in _IMAGE_EXT and (head.startswith(_IMAGE_MAGIC) or head[4:8] == b"ftyp"
                              or head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
        return True
    if ext in _FTYP:
        return head[4:8] in _ATOMS
    if ext in ("doc", "xls", "ppt", "msg"):
        return head.startswith(_OLE + _ZIP + (b"{\\rtf",)) or _texty(head)
    if ext == "pdf":
        return b"%PDF" in head  # a few bytes may come before it
    if ext == "mp3":
        return head.startswith(b"ID3") or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0)
    if ext == "flac":
        return head.startswith((b"fLaC", b"ID3"))
    return head.startswith(_MAGIC[ext])
