"""
Tests of the completeness check after a photo sync and of the file check.

Uses the made-up iCloud account of photo_account.
Run with: python3.8 -m unittest discover -s tests -v
"""

import os
import time
import types
import unittest

from photo_account import MB, Album, Box, Svc, cm, lib, photo, se, sm
import messages
import photo_check as pc

def make_foreign(folder):
    """Files of the same names, but not the photos: other sizes."""
    for d, _, names in os.walk(folder):
        for n in names:
            with open(os.path.join(d, n), "wb") as f:
                f.write(b"x")



keys = lambda p: [messages.classify(w) for w in p.warnings]


def path_of(box, name):
    return [os.path.join(d, x) for d, _, names in os.walk(box.dir) for x in names if x == name][0]


class CompletenessTest(unittest.TestCase):
    def test_complete(s):
        l = lib(300)
        b = Box(
            Svc(Album("All Photos", l), {"A": Album("A", l[:50])}), selected={"All Photos": True, "A": True}
        )
        s.assertEqual(b.run().warnings, [])
        s.assertEqual(b.run().warnings, [])

    def test_failed(s):
        b = Box(Svc(Album("All Photos", lib(30))))
        b.fail = {"https://x/3", "https://x/4"}
        s.assertEqual(keys(b.run()), [("photos_missing", ["2", "30", "All Photos"])])
        b.fail = set()
        s.assertEqual(b.run().warnings, [])

    def test_stale_rows_do_not_hide(s):
        l = lib(30)
        a = Album("All Photos", l)
        b = Box(Svc(a))
        b.run()
        a.p = l[10:] + [photo(i) for i in range(30, 40)]
        b.fail = {"https://x/35"}
        s.assertEqual(keys(b.run()), [("photos_missing", ["1", "30", "All Photos"])])

    def test_shared_count_too_high(s):
        b = Box(
            Svc(
                Album("All Photos", lib(10)),
                shared=Album("All Photos", [photo(i, zone="s") for i in range(500)], count=515),
            )
        )
        s.assertEqual(b.run().warnings, [])

    def test_count_alone_is_no_warning(s):
        """Apple's count can include photos that were moved or deleted."""
        a = Album("All Photos", lib(400), count=900)
        b = Box(Svc(a))
        s.assertEqual(b.run().warnings, [])
        # but then a photo that is gone may still be in iCloud
        os.remove(path_of(b, "IMG_00001.JPG"))
        a.p = a.p[2:]
        b.run()
        r = pc.check_files(b.id)
        s.assertEqual((r["missing"], r["gone"]), (1, 0))

    def test_count_too_low(s):
        b = Box(Svc(Album("All Photos", lib(300), count=49)))
        s.assertEqual(b.run().warnings, [])

    def test_stopped(s):
        b = Box(Svc(Album("All Photos", lib(300))))
        b.onfile = lambda u: se.request_stop(b.id)
        p = b.run()
        s.assertEqual((p.status, p.warnings), ("stopped", []))

    def test_foreign_file_is_reported_once(s):
        b = Box(Svc(Album("All Photos", lib(20))))
        b.run()
        sm.clear_all(b.id)
        make_foreign(b.dir)
        s.assertEqual(keys(b.run()), [("name_taken_foreign", ["20", "All Photos"])])

    def test_files(s):
        l = lib(20, live=MB)
        b = Box(
            Svc(Album("All Photos", l), {"A": Album("A", l)}),
            selected={"All Photos": True, "A": True},
            live_photos=True,
        )
        b.run()
        r = pc.check_files(b.id)
        s.assertEqual(
            [r[k] for k in ("status", "checked", "missing", "empty", "size")], ["done", 80, 0, 0, 0]
        )
        by = {}
        for x in sm.all_rows(b.id):
            if x["album"] == "All Photos":
                by[x["filename"]] = x["local_path"]
        os.remove(by["IMG_00001.JPG"])
        os.truncate(by["IMG_00002.JPG"], 0)
        os.truncate(by["IMG_00003.JPG"], 99)
        r = pc.check_files(b.id)
        s.assertEqual([r[k] for k in ("missing", "empty", "size")], [1, 2, 2])  # album links share the file
        b.run()
        s.assertEqual(pc.check_files(b.id)["missing"], 0)

    def test_converted(s):
        b = Box(Svc(Album("All Photos", lib(3))))
        b.run()
        x = sm.all_rows(b.id)[0]
        j = x["local_path"][:-4] + "x.jpg"
        open(j, "w").write("jpg")
        for al in ("All Photos", "A"):
            sm.mark_synced(b.id, "h", al, "X.HEIC" if al != "A" else "X.jpg", j, size=5 * MB)
        s.assertEqual(pc.check_files(b.id)["size"], 0)

    def test_immich_gone(s):
        b = Box(Svc(Album("All Photos", lib(3))))
        b.run()
        for x in sm.all_rows(b.id):
            os.remove(x["local_path"])
            sm.immich_mark(
                b.id,
                x["record_id"],
                "uploaded",
                asset_id="i" + x["record_id"],
                icloud_checksum=x["record_id"].replace("r", "c"),
            )
        old = cm.get_immich_settings
        o = {"mode": "upload", "keep_local_copy": False}
        try:
            cm.get_immich_settings = lambda a: o
            s.assertEqual(pc.check_files(b.id)["missing"], 0)
            o["keep_local_copy"] = True
            s.assertEqual(pc.check_files(b.id)["missing"], 3)
        finally:
            cm.get_immich_settings = old

    def test_handler_process(s):
        b = Box(Svc(Album("All Photos", lib(5))))
        b.run()
        os.makedirs(os.path.join(cm.PKG_VAR, "logs"), exist_ok=True)
        from handlers import check

        P = lambda **k: types.SimpleNamespace(getvalue=lambda n, d=None: dict(k, account_id=b.id).get(n, d))
        s.assertEqual(check.handle(P(action="status"))["data"]["status"], "never")
        s.assertEqual(check.handle(P(action="start"))["data"]["status"], "running")
        for _ in range(100):
            r = check.handle(P(action="status"))["data"]
            if r["status"] != "running":
                break
            time.sleep(0.1)
        s.assertEqual((r["status"], r["checked"]), ("done", 5))
        with se._account_lock(b.id):
            q = se.SyncProgress(b.id)
            q.status = "syncing"
            q.save()
            s.assertFalse(check.handle(P(action="start"))["success"])
        pc._save(b.id, {"status": "running", "started_at": 1})
        s.assertEqual(pc.load(b.id)["status"], "error")

    def test_file_gone_here_and_in_icloud(s):
        a = Album("All Photos", lib(20, live=MB))
        b = Box(Svc(a), live_photos=True)
        b.run()
        a.p = a.p[1:]
        a.photo_count = 19
        b.run()
        for name in ("IMG_00000.JPG", "IMG_00000.MOV", "IMG_00005.JPG"):
            os.remove(path_of(b, name))
        r = pc.check_files(b.id)
        s.assertEqual((r["missing"], r["gone"]), (1, 2))


if __name__ == "__main__":
    unittest.main()
