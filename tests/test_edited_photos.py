"""
Tests of the edited version of photos, saved next to the original.

Uses the made-up iCloud account of photo_account.
Run with: python3.8 -m unittest discover -s tests -v
"""

import os, time, unittest

from photo_account import SYNC_CONFIG, Album, Box, Svc, cm, photo, se, sm
import messages
from pyicloud_ipd.services import photos as ps


def edit(p, version=1, size=777, kind="public.jpeg", url=None):
    """Edit a photo in iCloud; the result belongs to the asset record."""
    p._asset["fields"].update({
        "resJPEGFullRes": {"value": {
            "size": size, "fileChecksum": "e%s-%d" % (p.id, version),
            "downloadURL": url or "https://x/e%s-%d?s=%d" % (p.id, version, size)}},
        "resJPEGFullFileType": {"value": kind}})
    p._parse()
    return p


def files(b):
    """{file name: size} of everything on the NAS."""
    return {n: os.stat(os.path.join(d, n)).st_size for d, _, names in os.walk(b.dir) for n in names}


def path(b, name):
    return next(os.path.join(d, name) for d, _, names in os.walk(b.dir) if name in names)


class EditedTest(unittest.TestCase):
    def box(s, photos, albums=None, **cfg):
        cfg.setdefault("edited_photos", True)
        return Box(Svc(Album("All Photos", photos), albums), **cfg)

    def test_off_by_default(s):
        s.assertIs(SYNC_CONFIG("none")["edited_photos"], False)
        b = s.box([edit(photo(1, 100))], edited_photos=False)
        b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100})

    def test_saved_next_to_the_original(s):
        b = s.box([edit(photo(1, 100)), photo(2, 100), edit(photo(3, 100, name="A.HEIC", live=50))], live_photos=True)
        p = b.run()
        s.assertEqual(files(b), {"IMG_00001.JPG": 100, "IMG_00001_edited.JPG": 777, "IMG_00002.JPG": 100,
                                 "A.HEIC": 100, "A.MOV": 50, "A_edited.JPG": 777})
        s.assertEqual((p.status, p.synced_photos, p.failed_photos, p.warnings), ("complete", 3, 0, []))
        s.assertEqual(sm.get_stats(b.id)["total_synced"], 3)
        s.assertEqual(sm.count_unique_records(b.id), 3)
        s.assertEqual(int(os.stat(path(b, "A_edited.JPG")).st_mtime), 1700000003)
        b.run()
        s.assertEqual(b.get, 0)

    def test_videos(s):
        """The video itself, not its still. Apple's type of an MP4 names no video."""
        photos = []
        for i, name, kind in ((1, "A.MOV", "com.apple.quicktime-movie"), (2, "B.MP4", "public.mpeg-4"),
                              (3, "C.MOV", "com.apple.quicktime-movie")):
            v = photo(i, 100, name=name)
            v._master["fields"]["itemType"]["value"] = kind
            edit(v, size=5)
            if i < 3:
                v._asset["fields"].update({
                    "resVidFullRes": {"value": {"size": 900 + i, "fileChecksum": "v%d" % i,
                                                "downloadURL": "https://x/v%d?s=%d" % (i, 900 + i)}},
                    "resVidFullFileType": {"value": "com.apple.quicktime-movie"}})
            v._parse()
            photos.append(v)
        b = s.box(photos)
        r = b.run()
        s.assertEqual(files(b), {"A.MOV": 100, "A_edited.MOV": 901, "B.MP4": 100, "B_edited.MOV": 902, "C.MOV": 100})
        s.assertEqual((r.synced_photos, r.failed_photos), (3, 0))
        b.run()
        s.assertEqual(b.get, 0)

    def test_live_photo_keeps_the_still(s):
        p = edit(photo(1, 100, name="A.HEIC", live=50))
        p._asset["fields"]["resVidFullRes"] = {"value": {"size": 9, "fileChecksum": "v", "downloadURL": "https://x/v?s=9"}}
        p._parse()
        b = s.box([p])
        b.run()
        s.assertEqual(files(b), {"A.HEIC": 100, "A_edited.JPG": 777})

    def test_switched_on_later(s):
        b = s.box([edit(photo(1, 100))], edited_photos=False)
        b.run()
        b.cfg["edited_photos"] = True
        b.run()
        s.assertEqual((b.get, sorted(files(b))), (1, ["IMG_00001.JPG", "IMG_00001_edited.JPG"]))

    def test_edited_again_and_undone(s):
        p = edit(photo(1, 100))
        b = s.box([p])
        b.run()
        edit(p, 2, 888)
        b.run()
        s.assertEqual((b.get, files(b)), (1, {"IMG_00001.JPG": 100, "IMG_00001_edited.JPG": 888}))
        del p._asset["fields"]["resJPEGFullRes"]
        p._parse()
        r = b.run()
        s.assertEqual((b.get, len(files(b)), r.warnings), (0, 2, []))

    def test_missing_file_comes_back(s):
        b = s.box([edit(photo(1, 100))])
        b.run()
        os.remove(path(b, "IMG_00001_edited.JPG"))
        b.run()
        s.assertEqual((b.get, files(b)["IMG_00001_edited.JPG"]), (1, 777))

    def test_foreign_file_is_kept(s):
        b = s.box([edit(photo(1, 100))], edited_photos=False)
        b.run()
        foreign = os.path.join(os.path.dirname(path(b, "IMG_00001.JPG")), "IMG_00001_edited.JPG")
        with open(foreign, "w") as f:
            f.write("mine")
        b.cfg["edited_photos"] = True
        r = b.run()
        s.assertEqual((b.get, files(b)["IMG_00001_edited.JPG"]), (0, 4))
        s.assertEqual([messages.classify(w) for w in r.warnings], [("name_taken_foreign", ["1", "All Photos"])])
        b.cfg["conflict"] = "rename"
        b.run()
        s.assertEqual((files(b)["IMG_00001_edited.JPG"], files(b)["IMG_00001_edited_1.JPG"]), (4, 777))
        b.run()
        s.assertEqual(b.get, 0)

    def test_same_name_heic_and_jpg(s):
        heic, jpg = photo(1, 100, name="A.HEIC"), photo(2, 100, name="A.JPG")
        for later in (False, True):
            b = s.box([edit(heic, size=11), jpg if later else edit(jpg, size=22)])
            b.run()
            if later:
                edit(jpg, size=22)
                b.run()
            got = files(b)
            s.assertEqual(sorted((got["A_edited.JPG"], got["A_edited_1.JPG"])), [11, 22])
            b.run()
            s.assertEqual(b.get, 0)
            del jpg._asset["fields"]["resJPEGFullRes"]
            jpg._parse()

    def test_name_of_another_photo(s):
        """A photo that is called like the edited version, in either order."""
        named = photo(2, 100, name="IMG_00001_edited.JPG")
        for first, both in (([named], [named, edit(photo(1, 100))]),
                            ([edit(photo(1, 100))], [edit(photo(1, 100)), named])):
            for conflict in ("skip", "overwrite"):
                album = Album("All Photos", first)
                b = Box(Svc(album), edited_photos=True, conflict=conflict)
                b.run()
                album.p, album.photo_count = both, 2
                r = b.run()
                s.assertEqual((sorted(files(b).values()), r.warnings), ([100, 100, 777], []))
                b.run()
                s.assertEqual(b.get, 0)

    def test_albums_link_only_the_same_version(s):
        p = edit(photo(1, 100))
        b = s.box([p], {"A": Album("A", [p])}, selected={"All Photos": True, "A": False})
        b.run()
        b.cfg["albums"]["selected"]["A"] = True
        b.run()
        both = [os.path.join(d, n) for d, _, names in os.walk(b.dir) for n in names if "_edited" in n]
        s.assertEqual((b.get, len(both), os.stat(both[0]).st_nlink), (0, 2, 2))
        # The library still has version 1 when only the album is synced
        b.cfg["albums"]["selected"] = {"All Photos": False, "A": True}
        edit(p, 2, 888)
        b.run()
        s.assertEqual(sorted(os.stat(f).st_size for f in both), [777, 888])
        b.cfg["albums"]["selected"] = {"All Photos": True, "A": True}
        b.run()
        s.assertEqual([os.stat(f).st_size for f in both], [888, 888])

    def test_old_version_is_not_linked(s):
        p = edit(photo(1, 100))
        b = s.box([p], {"A": Album("A", [p])}, selected={"All Photos": True, "A": False})
        b.run()
        edit(p, 2, 888)
        b.cfg["albums"]["selected"] = {"All Photos": False, "A": True}
        b.run()
        sizes = sorted(os.stat(os.path.join(d, n)).st_size
                       for d, _, names in os.walk(b.dir) for n in names if "_edited" in n)
        s.assertEqual((b.get, sizes), (1, [777, 888]))

    def test_failed_download_is_retried(s):
        b = s.box([edit(photo(1, 100))])
        b.fail = {"https://x/er1-1"}
        s.assertEqual(b.run().failed_photos, 1)
        b.fail = set()
        s.assertEqual(b.run().failed_photos, 0)
        s.assertIn("IMG_00001_edited.JPG", files(b))

    def test_heic_result_converted(s):
        b = s.box([edit(photo(1, 100), kind="public.heic")], formats="jpg_only")
        def convert(src, quality=85, mtime=None):
            out = os.path.splitext(src)[0] + ".jpg"
            with open(out, "w") as f:
                f.write("jpg")
            return out
        old = se.heic_converter.can_convert, se.heic_converter.convert_to_jpg
        se.heic_converter.can_convert, se.heic_converter.convert_to_jpg = lambda: True, convert
        try:
            b.run()
            s.assertEqual(sorted(files(b)), ["IMG_00001.JPG", "IMG_00001_edited.jpg"])
            b.run()
            s.assertEqual(b.get, 0)
        finally:
            se.heic_converter.can_convert, se.heic_converter.convert_to_jpg = old

    def test_expired_link_is_renewed(s):
        """The link of the edited version comes from the asset record."""
        p = edit(photo(1, 100), url="https://x/old?e=%d&s=777" % (time.time() - 5))
        fresh = edit(photo(1, 100), 2, 888)
        b = s.box([p])
        svc = ps.PhotosService.__new__(ps.PhotosService)
        asked = []
        def lookup(names, zone_id=None):
            asked.extend(names)
            return {"records": [r for r in (fresh._master, fresh._asset) if r["recordName"] in names]}
        svc._lookup_records = lookup
        b.svc.batch_refresh_photo_urls = svc.batch_refresh_photo_urls
        r = b.run()
        s.assertEqual((asked, r.failed_photos), (["a1"], 0))
        s.assertEqual(files(b)["IMG_00001_edited.JPG"], 888)
        p._asset = fresh._asset
        p._parse()
        b.run()
        s.assertEqual(b.get, 0)  # saved with the checksum of the new version

    def test_deleted_after_the_immich_upload(s):
        b = s.box([edit(photo(1, 100))])
        b.run()
        rid = "r1#edited"
        checksum = sm.get_synced_checksums(b.id, "All Photos")[rid][0]
        for r, c in (("r1", "c1"), (rid, checksum)):
            sm.immich_mark(b.id, r, "uploaded", asset_id="i" + r, icloud_checksum=c)
        s.assertEqual(set(sm.immich_cleanup_candidates(b.id, "All Photos")), {"r1", rid})
        for n in list(files(b)):
            os.remove(path(b, n))
        old = cm.get_immich_settings, se._ImmichUploader
        cm.get_immich_settings = lambda a: {"mode": "upload", "keep_local_copy": False}
        seen = {}
        class Uploader:
            keep_local = shared_albums = False
            def __init__(self, *a): pass
            def album(self, name, key, meta=None, title=None): seen.update(meta)
            def finish(self): pass
        se._ImmichUploader = Uploader
        try:
            b.run()
        finally:
            cm.get_immich_settings, se._ImmichUploader = old
        s.assertEqual((b.get, files(b), set(seen)), (0, {}, {"r1", rid}))


if __name__ == "__main__":
    unittest.main()
