"""
Photos deleted for good that Apple still lists (#47).

Uses the made-up iCloud account of photo_account.
Run with: python3.8 -m unittest discover -s tests -v
"""

import os
import unittest

from photo_account import Album, Box, Svc, lib, photo, sm
import photo_check as pc
from pyicloud_ipd.services.photos import PhotoAsset


def gone(p):
    """What Apple still lists of a photo that was deleted for good."""
    fields = {"isDeleted": {"value": 1}, "isExpunged": {"value": 1}}
    return PhotoAsset({"recordName": p._master["recordName"], "fields": dict(fields)},
                      {"recordName": p._asset["recordName"], "fields": dict(fields)})


def files(box):
    return sorted(n for _, _, names in os.walk(box.dir) for n in names)


class ExpungedTest(unittest.TestCase):
    def test_neither_failed_nor_saved_again(s):
        first, second = photo(1, 100), photo(2, 100)
        a = Album("All Photos", [first, second, photo(3, 100)])
        b = Box(Svc(a))
        b.run()
        paths = sm.get_synced_ids(b.id, "All Photos")
        a.p = [gone(first), gone(second), photo(3, 100), gone(photo(4, 100))]  # 4: never saved
        for _ in range(2):
            p = b.run()
            s.assertEqual((p.status, p.failed_photos, p.warnings, b.get), ("complete", 0, [], 0))
        s.assertEqual(files(b), ["IMG_00001.JPG", "IMG_00002.JPG", "IMG_00003.JPG"])
        s.assertEqual(sm.get_synced_ids(b.id, "All Photos"), paths)

    def test_a_missing_address_alone_is_still_a_failure(s):
        p = photo(1, 100)
        del p._master["fields"]["resOriginalRes"]["value"]["downloadURL"]
        s.assertEqual(Box(Svc(Album("All Photos", [p]))).run().failed_photos, 1)

    def test_the_list_is_not_short(s):
        a = pc._Album("All Photos", "photostream", 20)
        for p in lib(10):
            a.add(p)
        s.assertTrue(a.short)
        for i in range(10, 20):
            a.add_expunged(gone(photo(i)))
        s.assertFalse(a.short)
