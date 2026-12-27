"""
XMP Sidecar — favorites, titles and albums of the photos as files.

iCloud keeps them in its database, not in the photo. With the setting
"xmp_sidecars" they are written to <photo file name>.xmp next to the photo,
the name that darktable, digiKam and Immich read. Only photos that have
something to note get one.

    favorite              xmp:Rating 5
    title, description    dc:title, dc:description
    keywords, albums      dc:subject; with folders (Albums|Trips|Rome) in
                          lr:hierarchicalSubject

Photo programs write files of the same name. So each file carries a checksum
of itself: only one that is still exactly as written here is ever replaced or
removed. The photos themselves are never changed.
"""
import base64
import errno
import hashlib
import logging
import os
import plistlib
import re
from xml.etree import ElementTree
from xml.sax.saxutils import escape

import fs_mode
import path_guard
import sync_manifest

LOGGER = logging.getLogger("xmp_sidecar")

FAILED = "%d XMP file(s) could not be written"

_MARK = "icloudsync:Digest"
_NO_DIGEST = "0" * 64
_LR = "{http://ns.adobe.com/lightroom/1.0/}hierarchicalSubject"
_LI = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}li"
_MAX_SIZE = 1024 * 1024  # a sidecar written here is far smaller
# Characters XML does not allow, not even escaped
_NOT_XML = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _plain(raw):
    """Text of a base64 field, "" if it is not text."""
    try:
        return base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8").strip()
    except (TypeError, ValueError):
        return ""


def _keywords(raw):
    try:
        words = plistlib.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))
    except Exception:  # plistlib raises many kinds for data it does not know
        return ()
    if not isinstance(words, list):
        return ()
    return tuple(w.strip() for w in words if isinstance(w, str) and w.strip())


def details(photo):
    """(favorite, title, description, keywords) of a photo."""
    fields = (photo._asset or {}).get("fields", {})
    value = lambda name: (fields.get(name) or {}).get("value")
    return (photo.is_favorite, _plain(value("captionEnc")), _plain(value("extendedDescEnc")),
            _keywords(value("keywordsEnc")))


def _bag(tag, values):
    return "   <%s><rdf:Bag>%s</rdf:Bag></%s>\n" % (
        tag, "".join("<rdf:li>%s</rdf:li>" % v for v in values), tag)


def _text(tag, value):
    return '   <%s><rdf:Alt><rdf:li xml:lang="x-default">%s</rdf:li></rdf:Alt></%s>\n' % (tag, value, tag)


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def render(info, albums):
    """Content of the sidecar, None if there is nothing to note.

    albums: paths like "Albums|Trips|Rome"."""
    clean = lambda text: escape(_NOT_XML.sub("", text))
    favorite, title, description, keywords = info
    albums = sorted(albums)
    if not (favorite or title or description or keywords or albums):
        return None
    subjects = list(dict.fromkeys(list(keywords) + [a.rsplit("|", 1)[-1] for a in albums]))
    body = ""
    if favorite:
        body += "   <xmp:Rating>5</xmp:Rating>\n"
    if title:
        body += _text("dc:title", clean(title))
    if description:
        body += _text("dc:description", clean(description))
    if subjects:
        body += _bag("dc:subject", map(clean, subjects))
        body += _bag("lr:hierarchicalSubject", map(clean, dict.fromkeys(list(keywords) + albums)))
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="iCloud Sync">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
        '    xmlns:dc="http://purl.org/dc/elements/1.1/"\n'
        '    xmlns:lr="http://ns.adobe.com/lightroom/1.0/"\n'
        '    xmlns:icloudsync="https://github.com/Euphonique/iCloudSync/ns/"\n'
        '    ' + _MARK + '="' + _NO_DIGEST + '">\n'
        + body +
        '  </rdf:Description>\n </rdf:RDF>\n</x:xmpmeta>\n').encode("utf-8")
    return content.replace(_NO_DIGEST.encode(), _digest(content).encode(), 1)


def _is_ours(content):
    """True if the file is unchanged since it was written here.

    The digest is no secret, so anyone who may write to the target folder
    can make a file pass. Ours never have a document type or entities, so a
    file with them is not, and is never parsed: an entity bomb would blow
    up the memory of the sync."""
    if not content or b"<!DOCTYPE" in content or b"<!ENTITY" in content:
        return False
    m = re.search(re.escape(_MARK).encode() + b'="([0-9a-f]{64})"', content)
    return bool(m) and _digest(
        content[:m.start(1)] + _NO_DIGEST.encode() + content[m.end(1):]) == m.group(1).decode()


def _read(path):
    """Content of an existing sidecar, None if there is none, b"" if it is
    something that cannot be one of ours."""
    if os.path.islink(path):
        return b""
    try:
        if os.path.getsize(path) > _MAX_SIZE:
            return b""
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _albums_in(content):
    try:
        bag = ElementTree.fromstring(content).find(".//" + _LR)
    except ElementTree.ParseError:
        return set()
    return {li.text for li in bag.iter(_LI) if li.text and "|" in li.text} if bag is not None else set()


def _write(path, content):
    part = path + ".part"
    path_guard.drop_link(part)
    try:
        with open(part, "wb") as f:
            f.write(content)
        fs_mode.ensure_readable(part)
        os.replace(part, path)
    except OSError:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def follow(old_photo, new_photo, old_dir, new_dir):
    """The photo was moved to another target folder: take its sidecar along."""
    old, new = old_photo + ".xmp", new_photo + ".xmp"
    try:
        content = _read(old)
        if content and _is_ours(content):
            path_guard.check(old_dir, old)
            path_guard.check(new_dir, new)
            if not os.path.lexists(new):
                _write(new, content)
            os.remove(old)
    except OSError as e:
        LOGGER.warning("XMP file not moved: %s: %s", old, e)


class Collector:
    """Notes the photos of a sync run and writes the sidecars at its end,
    because only then all albums of a photo are known."""

    def __init__(self, account_id, target_dir):
        self.account_id, self.target_dir = account_id, target_dir
        self._details = {}  # photo id -> details(), None without any
        self._albums = {}   # photo id -> {"Albums|Trips|Rome"}
        self._path = None
        self._expected, self._listed = 0, set()
        # An album could not be read to its end. Albums noted earlier then
        # stay in the files, also those no longer found.
        self.incomplete = False

    def album(self, folder_key, album):
        """The photos added next are in this album."""
        self.album_done()
        # Libraries and the automatic albums (Videos, …) are no albums of the user
        if folder_key in ("photostream", "shared_library") or album.album_type in ("all", "smart", "burst"):
            return
        parts = ["Albums"] + [p for p in (album.parent_folder or "").split("/") if p] + [album.name]
        self._path = "|".join(_NOT_XML.sub("", p).replace("|", "/").strip() for p in parts)
        self._expected = album.photo_count or 0

    def album_done(self):
        """Apple listed fewer photos than it counts: nobody knows which are
        in the album."""
        if self._path and len(self._listed) < self._expected:
            self.incomplete = True
        self._path, self._expected, self._listed = None, 0, set()

    def add(self, photo):
        info = details(photo)
        self._details[photo.id] = info if any(info) else self._details.get(photo.id)
        if self._path:
            self._listed.add((photo._asset or {}).get("recordName") or photo.id)
            self._albums.setdefault(photo.id, set()).add(self._path)

    def write(self, progress):
        """Call after a complete run."""
        self.album_done()
        written = removed = foreign = failed = 0
        for row in sync_manifest.all_rows(self.account_id):
            # Rows of companion files are called "<photo id>#<kind>"
            photo_id, photo_path = row["record_id"].split("#", 1)[0], row["local_path"]
            if photo_id not in self._details or row["record_id"].endswith(sync_manifest.LIVE_SUFFIX):
                continue
            path = photo_path + ".xmp"
            info, albums = self._details[photo_id] or (False, "", "", ()), self._albums.get(photo_id, set())
            try:
                old = _read(path)
                if old is not None and not _is_ours(old):
                    foreign += 1
                    continue
                if old and self.incomplete:
                    albums = albums | _albums_in(old)
                new = render(info, albums)
                if new == old or (new and not os.path.exists(photo_path)):
                    continue
                path_guard.check(self.target_dir, path)
                if new:
                    _write(path, new)
                    written += 1
                else:
                    os.remove(path)
                    removed += 1
            except OSError as e:
                failed += 1
                LOGGER.warning("XMP file not written: %s: %s", path, e)
                if e.errno in (errno.ENOSPC, errno.EDQUOT):
                    break
        LOGGER.info("XMP files: %d written, %d removed, %d of other programs left alone, %d failed",
                    written, removed, foreign, failed)
        progress.files_changed += written + removed
        if failed:
            progress.warnings = (progress.warnings or []) + [FAILED % failed]
