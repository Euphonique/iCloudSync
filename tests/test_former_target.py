"""
Tests of photos recorded in a former target folder: not all files were there
when the others were moved, so their records still name the old folder.

Run with: python3.8 -m unittest discover -s tests -v
"""

import os, tempfile, unittest

import photo_account as base
from photo_account import Album, Box, Svc, photo


def files(folder):
    return sorted(os.path.relpath(os.path.join(d, n), folder) for d, _, names in os.walk(folder) for n in names)


class FormerTargetTest(unittest.TestCase):
    def moved(s, lib, **cfg):
        """An account whose target folder was changed, without any file."""
        b = Box(Svc(Album("All Photos", lib)), **cfg)
        b.run()
        old, before = b.dir, files(b.dir)
        for f in before:
            os.remove(os.path.join(old, f))
        b.dir = b.cfg["target_dir"] = tempfile.mkdtemp(dir=base.TMP)
        return b, old, before

    def test_missing_files_are_saved_in_the_new_folder(s):
        b, old, before = s.moved([photo(1, 9), photo(2, 9, live=5)], live_photos=True)
        s.assertEqual(len(before), 3)
        p = b.run()
        s.assertEqual((p.status, p.failed_photos, p.warnings), ("complete", 0, []))
        s.assertEqual((files(b.dir), files(old)), (before, []))
        s.assertTrue(all(r["local_path"].startswith(b.dir + os.sep) for r in base.sm.all_rows(b.id)))
        s.assertEqual((b.run().synced_photos, b.get), (0, 0))

    def test_file_that_is_still_in_the_old_folder(s):
        """Not downloaded again, as before."""
        b, old, before = s.moved([photo(1, 9)])
        path = os.path.join(old, before[0])
        with open(path, "wb") as f:
            f.write(bytes(9))
        s.assertEqual((b.run().failed_photos, b.get, files(b.dir)), (0, 0, []))

    def test_missing_file_in_the_present_folder(s):
        """Goes back to its place, also if the name is another one now."""
        b = Box(Svc(Album("All Photos", [photo(1, 9)])))
        b.run()
        before = files(b.dir)
        os.remove(os.path.join(b.dir, before[0]))
        b.cfg["photostream"] = dict(b.cfg["photostream"], folder_structure="flat")
        b.run()
        s.assertEqual((b.get, files(b.dir)), (1, before))


if __name__ == "__main__":
    unittest.main()
