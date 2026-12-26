"""
Tests of the second file of RAW+JPEG pairs, saved next to the first.

Uses the made-up iCloud account of photo_account.
Run with: python3.8 -m unittest discover -s tests -v
"""

import os
import unittest

from photo_account import SYNC_CONFIG, Album, Box, Svc, photo, sm
from test_edited_photos import edit, files, path


def pair(p, size=333, kind="com.adobe.raw-image"):
    p._master["fields"].update({
        "resOriginalAltRes": {"value": {"size": size, "fileChecksum": "p" + p.id,
                                        "downloadURL": "https://x/p%s?s=%d" % (p.id, size)}},
        "resOriginalAltFileType": {"value": kind}})
    p._parse()
    return p


class PairTest(unittest.TestCase):
    def box(s, photos, **cfg):
        cfg.setdefault("raw_pairs", True)
        return Box(Svc(Album("All Photos", photos)), **cfg)

    def test_off_by_default(s):
        s.assertIs(SYNC_CONFIG("none")["raw_pairs"], False)
        b = s.box([pair(photo(1, 100))], raw_pairs=False)
        b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100})

    def test_saved_next_to_the_first(s):
        raw = pair(photo(2, 100, name="B.CR2"), 44, "public.jpeg")
        b = s.box([pair(photo(1, 100)), raw, photo(3, 100)])
        p = b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100, "IMG_00001.DNG": 333, "B.CR2": 100, "B.JPG": 44,
                                 "IMG_00003.JPG": 100})
        s.assertEqual((p.synced_photos, p.failed_photos, p.warnings), (3, 0, []))
        s.assertEqual((sm.get_stats(b.id)["total_synced"], sm.count_unique_records(b.id)), (3, 3))
        b.run()
        s.assertEqual(b.get, 0)

    def test_switched_on_later_and_missing_file(s):
        b = s.box([pair(photo(1, 100))], raw_pairs=False)
        b.run()
        b.cfg["raw_pairs"] = True
        b.run()
        s.assertEqual((b.get, len(files(b))), (1, 2))
        os.remove(path(b, "IMG_00001.DNG"))
        b.run()
        s.assertEqual((b.get, len(files(b))), (1, 2))

    def test_name_of_the_own_photo(s):
        """Both files are called A.JPG: the second one gets another name."""
        for later in (False, True):
            b = s.box([pair(photo(1, 100, name="A.JPG"), kind="public.jpeg")], raw_pairs=not later)
            b.run()
            b.cfg["raw_pairs"] = True
            b.run()
            s.assertEqual(files(b), {"A.JPG": 100, "A_1.JPG": 333})
            b.run()
            s.assertEqual(b.get, 0)

    def test_foreign_file_is_kept(s):
        b = s.box([pair(photo(1, 100))], raw_pairs=False)
        b.run()
        with open(os.path.join(os.path.dirname(path(b, "IMG_00001.JPG")), "IMG_00001.DNG"), "w") as f:
            f.write("mine")
        b.cfg["raw_pairs"] = True
        b.run()
        s.assertEqual(files(b)["IMG_00001.DNG"], 4)

    def test_with_edit_and_live_photo(s):
        b = s.box([edit(pair(photo(1, 100, name="A.HEIC", live=50)))], edited_photos=True, live_photos=True)
        b.run()
        s.assertEqual(files(b), {"A.HEIC": 100, "A.DNG": 333, "A.MOV": 50, "A_edited.JPG": 777})
        b.run()
        s.assertEqual(b.get, 0)


if __name__ == "__main__":
    unittest.main()
