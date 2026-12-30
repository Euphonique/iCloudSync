"""
Tests of files that are there but not in the sync database: after "Reset sync
database", or files of iCloud Photo Sync whose records were missing (#52).
With the name and size of the original in iCloud they are recorded, not
skipped on every sync.

Run with: python3.8 -m unittest discover -s tests -v
"""

import os
import unittest

import photo_account as base
from photo_account import Album, Box, Svc, photo


def files(folder):
    return sorted(os.path.relpath(os.path.join(d, n), folder) for d, _, names in os.walk(folder) for n in names)


class AdoptTest(unittest.TestCase):
    def reset(s, lib, **cfg):
        """Synced once, then the database is gone."""
        b = Box(Svc(Album("All Photos", lib)), **cfg)
        b.run()
        before = files(b.dir)
        base.sm.clear_all(b.id)
        return b, before

    def test_files_are_recorded_again(s):
        b, before = s.reset([photo(1, 9), photo(2, 9, live=5)], live_photos=True)
        p = b.run()
        s.assertEqual((b.get, p.failed_photos, p.warnings), (0, 0, []))
        s.assertEqual(files(b.dir), before)
        s.assertEqual(len(base.sm.all_rows(b.id)), 3)
        s.assertEqual((b.run().synced_photos, b.get), (0, 0))

    def test_other_size_is_not_ours(s):
        b, before = s.reset([photo(1, 9)])
        path = os.path.join(b.dir, before[0])
        with open(path, "wb") as f:
            f.write(bytes(4))
        p = b.run()
        s.assertEqual((b.get, base.sm.all_rows(b.id)), (0, []))
        s.assertEqual(len(p.warnings), 1)
        s.assertEqual(os.path.getsize(path), 4)

    def test_link_is_not_ours(s):
        b, before = s.reset([photo(1, 9)])
        path = os.path.join(b.dir, before[0])
        outside = os.path.join(base.TMP, "outside.jpg")
        os.rename(path, outside)
        os.symlink(outside, path)
        p = b.run()
        s.assertEqual((b.get, base.sm.all_rows(b.id), len(p.warnings)), (0, [], 1))

    def test_converted_copies_stay_skipped(s):
        """With HEIC to JPG the file on disk is not the original."""
        b, before = s.reset([photo(1, 9)], formats="jpg_only")
        b.run()
        s.assertEqual(b.get, 0)


if __name__ == "__main__":
    unittest.main()
