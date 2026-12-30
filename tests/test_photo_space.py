"""
Tests of the free space check of the photo sync.

Uses the made-up iCloud account of photo_account.
Run with: python3.8 -m unittest discover -s tests -v
"""

import os
import unittest

from photo_account import GB, MB, Album, Box, Svc, lib, photo, se, sm
import messages
import notifier
import photo_space

def make_foreign(folder):
    """Files of the same names, but not the photos: other sizes."""
    for d, _, names in os.walk(folder):
        for n in names:
            with open(os.path.join(d, n), "wb") as f:
                f.write(b"x")



class SpaceTest(unittest.TestCase):
    def during(s, b):
        seen = []
        b.onfile = lambda u: seen.append(list(se.SyncProgress.load(b.id).warnings))
        p = b.run()
        return p, (seen[0] if seen else None)

    def test_first_run_low_space(s):
        b = Box(Svc(Album("All Photos", lib(600))))
        b.free = 5 * GB
        p, w = s.during(b)
        s.assertEqual(p.status, "complete")
        s.assertEqual(len(w), 1)
        k, a = messages.classify(w[0])
        s.assertEqual((k, a), ("photo_space", ["5.9 GB", "5.0 GB"]))
        s.assertEqual(b.notes[0][0], "photo_space")
        s.assertEqual(p.warnings, [])
        s.assertEqual(p.synced_photos, 600)
        b.notes.clear()
        b.free = 0
        p = b.run()
        s.assertEqual((p.warnings, b.notes), ([], []))

    def test_enough(s):
        b = Box(Svc(Album("All Photos", lib(600))))
        p, w = s.during(b)
        s.assertEqual((w, b.notes), ([], []))

    def test_album_in_library(s):
        l = lib(300)
        b = Box(Svc(Album("All Photos", l), {"A": Album("A", l)}), selected={"All Photos": True, "A": True})
        b.free = int(4.5 * GB)
        p, w = s.during(b)
        s.assertEqual(w, [])
        b = Box(Svc(Album("All Photos", l), {"A": Album("A", l)}), selected={"All Photos": False, "A": True})
        b.free = 3 * GB
        p, w = s.during(b)
        s.assertEqual(len(w), 1)

    def test_live_and_shared(s):
        sh = [photo(i, zone="s", live=10 * MB) for i in range(300)]
        b = Box(
            Svc(Album("All Photos", lib(300)), shared=Album("All Photos", sh, count=310)), live_photos=True
        )
        b.free = 9 * GB
        p, w = s.during(b)
        s.assertEqual(messages.classify(w[0])[1][0], "9.0 GB")
        s.assertEqual(p.synced_photos, 600)
        b.free = 0
        p = b.run()
        s.assertEqual(p.warnings, [])  # 10 phantom entries stay quiet

    def test_name_taken_quiet(s):
        b = Box(Svc(Album("All Photos", lib(50))))
        b.run()
        sm.clear_all(b.id)
        make_foreign(b.dir)
        os.remove(photo_space._state_path(b.id))
        b.run()
        b.free = 0
        b.notes.clear()
        p = b.run()
        s.assertEqual([messages.classify(w)[0] for w in p.warnings], ["name_taken_foreign"])
        s.assertEqual(b.notes, [])

    def test_new_after_known(s):
        l = lib(600)
        a = Album("All Photos", l)
        b = Box(Svc(a))
        b.run()
        a.p = l + [photo(i) for i in range(600, 700)]
        a.photo_count = 700
        a.calls = 0
        b.free = GB + 500 * MB
        p, w = s.during(b)
        s.assertEqual(messages.classify(w[0])[1][0], "1000 MB")

    def test_both(s):
        b = Box(Svc(Album("All Photos", [photo(i, name="I%d.HEIC" % i) for i in range(100)])), formats="both")
        b.free = 2 * GB
        p, w = s.during(b)
        s.assertEqual(messages.classify(w[0])[1][0], "2.0 GB")

    def test_failed_estimate(s):
        a = Album("All Photos", lib(20))
        b = Box(Svc(a))
        o = photo_space._sample_average
        photo_space._sample_average = lambda *x: 1 / 0
        try:
            p = b.run()
        finally:
            photo_space._sample_average = o
        s.assertEqual((p.status, p.synced_photos), ("complete", 20))

    def test_immich_no_local(s):
        plan = [("A", "albums", "", 100, 0), ("B", "albums", "", 100, 0)]
        v = Svc(None, {"A": Album("A", lib(100)), "B": Album("B", lib(100))})
        b = Box(v)
        f = lambda k: photo_space.estimate(b.id, v, plan, {}, b.dir, "Shared", k)
        s.assertEqual((f(True), f(False)), (2000 * MB, 1000 * MB))

    def test_deleted_in_icloud_do_not_hide_new_ones(s):
        a = Album("All Photos", lib(600))
        b = Box(Svc(a))
        b.run()
        a.p = a.p[400:]
        a.photo_count = 200
        b.run()
        a.p = a.p + [photo(i) for i in range(1000, 1300)]
        a.photo_count = 500
        b.free = 2 * GB
        b.run()
        s.assertEqual(b.notes[0][1][1], "2.9 GB")
        sm.clear_all(b.id)  # never more than the library has
        s.assertLessEqual(
            photo_space.estimate(
                b.id, b.svc, [("All Photos", "photostream", "", 500, 0)], {}, b.dir, "Shared"
            ),
            5000 * MB,
        )

    def test_sequential_list(s):
        class Sequential(Album):
            sequential = True

            def photos(s, limit=100, offset=0, direction="ASCENDING"):
                assert direction == "ASCENDING" and offset in (0, getattr(s, "at", 0)), offset
                s.at = offset + limit
                return super().photos(limit, offset, direction)

        shared = Sequential("All Photos", [photo(i, zone="s") for i in range(1200)])
        b = Box(Svc(Album("All Photos", []), shared=shared))
        b.free = 5 * GB
        p = b.run()
        s.assertEqual((p.synced_photos, p.warnings), (1200, []))
        s.assertEqual(b.notes[0][1][1], "11.7 GB")

    def test_texts(s):
        old = notifier._dsm_language
        try:
            for lang in ("enu", "ger", "chs", "nld"):
                notifier._dsm_language = lambda: lang
                title, text = notifier.render("photo_space_title", "photo_space_msg", ["a@b", "2 GB", "1 GB"])
                s.assertNotIn("photo_space", title + text)
                for part in ("a@b", "2 GB", "1 GB"):
                    s.assertIn(part, text)
        finally:
            notifier._dsm_language = old


if __name__ == "__main__":
    unittest.main()
