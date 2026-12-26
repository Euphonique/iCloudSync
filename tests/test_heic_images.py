"""Tests for HEIC files that hold several images.

Run with: python3.8 -m unittest discover -s tests -v
Needs no DSM, no network and no iCloud account. The HEIC files are made up:
only their index is real. A small script stands in for heif-convert and
writes the same files as the real one.
"""
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "spk", "icloudsync", "src")
sys.path[:0] = [os.path.join(SRC, "lib"), os.path.join(SRC, "lib", "vendor")]
sys.dont_write_bytecode = True

import heic_converter
import heif_images


def box(kind, *content):
    data = b"".join(content)
    return struct.pack(">I4s", 8 + len(data), kind) + data


def heic(main, items, references=(), wide=False):
    """items: (id, type, hidden), references: (type, from id, to id).
    wide: the variant with 32 bit ids."""
    number = ">I" if wide else ">H"
    infe = [box(b"infe", bytes([3 if wide else 2, 0, 0, int(hidden)]), struct.pack(number, i),
                b"\0\0", kind, b"\0") for i, kind, hidden in items]
    full = bytes([int(wide), 0, 0, 0])
    return box(b"ftyp", b"heic", b"\0\0\0\0") + box(
        b"meta", b"\0\0\0\0",
        box(b"pitm", full, struct.pack(number, main)),
        box(b"iinf", full, struct.pack(number, len(items)), *infe),
        box(b"iref", full, *[box(kind, struct.pack(number, a), b"\0\1", struct.pack(number, b))
                             for kind, a, b in references])) + box(b"mdat", b"pixels")


ONE = heic(1, [(1, b"hvc1", 0)])
TWO = heic(1, [(1, b"hvc1", 0), (2, b"hvc1", 0)])
# The main image has the higher id, and comes first in the file
SECOND = heic(7, [(7, b"hvc1", 0), (3, b"hvc1", 0)])
# What an iPhone writes: tiles, thumbnail, gain map and Exif are no images of their own
PHONE = heic(49, [(1, b"hvc1", 1), (2, b"hvc1", 1), (49, b"grid", 0), (50, b"hvc1", 0),
                  (51, b"Exif", 1), (52, b"hvc1", 0)],
             [(b"dimg", 49, 1), (b"thmb", 50, 49), (b"auxl", 52, 49)])

# Like heif-convert: N images give N numbered files, one gives the file asked for
CONVERTER = """#!/bin/sh
out="$4"
if [ %(count)d = 1 ]; then echo image1 > "$out"; exit %(code)d; fi
i=1
while [ $i -le %(count)d ]; do echo "image$i" > "${out%%.*}-$i.jpg"; i=$((i+1)); done
exit %(code)d
"""


class HeicTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="icloudsync-test-")
        self.addCleanup(shutil.rmtree, self.dir)
        self.photos = os.path.join(self.dir, "photos")
        os.mkdir(self.photos)

    def file(self, data, name="a.heic"):
        path = os.path.join(self.photos, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def convert(self, data, count, code=0):
        """(content of the JPG or None, files in the folder)"""
        binary = os.path.join(self.dir, "heif-convert")
        with open(binary, "w") as f:
            f.write(CONVERTER % {"count": count, "code": code})
        os.chmod(binary, 0o755)
        backend = {"cmd": "heif-convert", "binary": binary, "source": "test"}
        path = self.file(data)
        with mock.patch.object(heic_converter, "_BACKEND", backend), \
                mock.patch.object(heic_converter, "_PILLOW_OK", False):
            jpg = heic_converter.convert_to_jpg(path, mtime=1700000000)
        content = None
        if jpg:
            self.assertEqual(os.stat(jpg).st_mtime, 1700000000)
            with open(jpg) as f:
                content = f.read().strip()
        return content, sorted(os.listdir(self.photos))

    def test_main_image(self):
        wide = heic(70001, [(70000, b"hvc1", 0), (70001, b"hvc1", 0)], [(b"thmb", 5, 70001)], wide=True)
        for name, data, expected in (("one", ONE, (1, 1)), ("two", TWO, (1, 2)), ("second", SECOND, (2, 2)),
                                     ("phone", PHONE, (1, 1)), ("wide", wide, (2, 2))):
            with self.subTest(name):
                self.assertEqual(heif_images.main_image(self.file(data)), expected)

    def test_unreadable_index(self):
        for data in (b"", b"no HEIC at all", TWO[:60], heic(9, [(1, b"hvc1", 0)]),
                     box(b"meta", b"\0\0\0\0", box(b"iinf")), box(b"meta", b"\0\0\0\0", b"\0\0\0\1pitm")):
            with self.subTest(data=data):
                self.assertIsNone(heif_images.main_image(self.file(data)))
        self.assertIsNone(heif_images.main_image(os.path.join(self.dir, "missing.heic")))

    def test_one_image(self):
        for data in (ONE, PHONE):
            self.assertEqual(self.convert(data, 1), ("image1", ["a.heic", "a.jpg"]))

    def test_main_image_is_kept(self):
        self.assertEqual(self.convert(TWO, 2), ("image1", ["a.heic", "a.jpg"]))
        self.assertEqual(self.convert(SECOND, 2), ("image2", ["a.heic", "a.jpg"]))

    def test_unclear_or_failed(self):
        """No JPG rather than one of the wrong image, and nothing left behind."""
        for data, count, code in ((TWO, 3, 0), (ONE, 2, 0), (b"no index", 2, 0), (TWO, 2, 1)):
            with self.subTest(count=count, code=code):
                self.assertEqual(self.convert(data, count, code), (None, ["a.heic"]))

    def test_other_files_stay(self):
        self.file(b"x", "a-1.jpg")
        self.file(b"x", ".a.jpg.icloudsync-tmp-9.jpg")  # left by an interrupted run
        self.assertEqual(self.convert(TWO, 2), ("image1", ["a-1.jpg", "a.heic", "a.jpg"]))

    def test_not_through_links(self):
        target = os.path.join(self.dir, "secret")
        with open(target, "w") as f:
            f.write("secret")
        os.symlink(target, os.path.join(self.photos, ".a.jpg.icloudsync-tmp-1.jpg"))
        self.assertEqual(self.convert(TWO, 2)[0], "image1")
        with open(target) as f:
            self.assertEqual(f.read(), "secret")

    def test_has_more_images(self):
        """With "JPG only" the HEIC is deleted, unless it holds more than the JPG."""
        for data, more in ((ONE, False), (PHONE, False), (TWO, True), (b"no index", False)):
            self.assertEqual(heic_converter.has_more_images(self.file(data)), more)


if __name__ == "__main__":
    unittest.main()
