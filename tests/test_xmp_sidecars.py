"""
Tests of the XMP files with favorite, title and albums next to the photos.

Uses the made-up iCloud account of photo_account.
Run with: python3.8 -m unittest discover -s tests -v
"""

import base64, os, plistlib, unittest
from unittest import mock
from xml.etree import ElementTree

import photo_account as base
from photo_account import Album, Box, Svc, cm, photo, se
import messages, move_engine, xmp_sidecar as xs

NS = {"rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#", "dc": "http://purl.org/dc/elements/1.1/",
      "xmp": "http://ns.adobe.com/xap/1.0/", "lr": "http://ns.adobe.com/lightroom/1.0/"}


def path(b, name):
    return next(os.path.join(d, name) for d, _, names in os.walk(b.dir) if name in names)


def note(p, favorite=None, title=None, text=None, words=None):
    b64 = lambda b: {"value": base64.b64encode(b).decode()}
    f = p._asset["fields"]
    if favorite is not None:
        f["isFavorite"] = {"value": int(favorite)}
    if title is not None:
        f["captionEnc"] = b64(title.encode())
    if text is not None:
        f["extendedDescEnc"] = b64(text.encode())
    if words is not None:
        f["keywordsEnc"] = b64(plistlib.dumps(words, fmt=plistlib.FMT_BINARY))
    p._parse()
    return p


def album(name, photos, folder="", kind="user"):
    a = Album(name, photos)
    a.album_type, a.parent_folder = kind, folder
    return a


def sidecars(b):
    return sorted(os.path.relpath(os.path.join(d, n), b.dir) for d, _, names in os.walk(b.dir)
                  for n in names if ".xmp" in n)


def read(file):
    """(rating, title, description, subjects, hierarchical subjects)"""
    root = ElementTree.parse(file).getroot()
    one = lambda x: (root.find(".//" + x, NS).text if root.find(".//" + x, NS) is not None else None)
    many = lambda x: [li.text for li in root.findall(".//%s//rdf:li" % x, NS)]
    return (one("xmp:Rating"), one("dc:title//rdf:li"), one("dc:description//rdf:li"),
            many("dc:subject"), many("lr:hierarchicalSubject"))


class XmpTest(unittest.TestCase):
    def box(s, photos, albums=None, **cfg):
        cfg.setdefault("xmp_sidecars", True)
        cfg.setdefault("selected", dict({"All Photos": True}, **{k: True for k in albums or {}}))
        return Box(Svc(Album("All Photos", photos), albums), **cfg)

    def test_off_by_default(s):
        s.assertIs(base.SYNC_CONFIG("none")["xmp_sidecars"], False)
        b = s.box([note(photo(1, 9), True)], xmp_sidecars=False)
        b.run()
        s.assertEqual(sidecars(b), [])

    def test_content(s):
        p = note(photo(1, 9), True, 'Tom & "Ann" <3 é\x01', "Line 1\nLine 2", ["sea", "sun"])
        b = s.box([p, photo(2, 9), note(photo(3, 9), False, "", "", [])],
                  {"Trips/Rome": album("Rome", [p], "Trips"), "Videos": album("Videos", [p], kind="smart"),
                   "A|B": album("A|B", [p])})
        r = b.run()
        s.assertEqual((r.status, r.warnings, len(sidecars(b))), ("complete", [], 4))  # library and three albums
        s.assertEqual({os.path.basename(x) for x in sidecars(b)}, {"IMG_00001.JPG.xmp"})
        want = ("5", 'Tom & "Ann" <3 é', "Line 1\nLine 2", ["sea", "sun", "A/B", "Rome"],
                ["sea", "sun", "Albums|A/B", "Albums|Trips|Rome"])
        for x in sidecars(b):
            s.assertEqual(read(os.path.join(b.dir, x)), want)

    def test_second_run_writes_nothing(s):
        p = photo(1, 9)
        b = s.box([p], {"A": album("A", [p])})
        s.assertEqual(b.run().files_changed, 2)
        file = path(b, "IMG_00001.JPG.xmp")
        before = os.stat(file).st_mtime_ns, os.stat(file).st_ino
        s.assertEqual(b.run().files_changed, 0)
        s.assertEqual((os.stat(file).st_mtime_ns, os.stat(file).st_ino), before)

    def test_changed_in_icloud(s):
        p = note(photo(1, 9), True, "Old")
        b = s.box([p])
        b.run()
        note(p, False, "New")
        b.run()
        s.assertEqual(read(path(b, "IMG_00001.JPG.xmp"))[:2], (None, "New"))
        note(p, False, "")
        b.run()
        s.assertEqual((sidecars(b), b.get), ([], 0))

    def test_files_of_other_programs(s):
        """Neither replaced nor removed, also if they were ours before."""
        p, q = note(photo(1, 9), True), note(photo(2, 9), True)
        b = s.box([p, q])
        b.run()
        ours, other = path(b, "IMG_00001.JPG.xmp"), path(b, "IMG_00002.JPG.xmp")
        with open(ours) as f:
            changed = f.read().replace(">5<", ">3<")
        for file, text in ((ours, changed), (other, "<darktable/>")):
            with open(file, "w") as f:
                f.write(text)
        note(p, False), note(q, False)
        r = b.run()
        s.assertEqual((open(ours).read(), open(other).read(), r.warnings), (changed, "<darktable/>", []))

    def test_link_is_not_followed(s):
        b = s.box([note(photo(1, 9), True)], xmp_sidecars=False)
        b.run()
        victim = os.path.join(base.TMP, "victim")
        open(victim, "w").close()
        for end in (".xmp", ".xmp.part"):
            os.symlink(victim, path(b, "IMG_00001.JPG") + end)
            b.cfg["xmp_sidecars"] = True
            b.run()
            s.assertEqual(os.path.getsize(victim), 0)
            if end == ".xmp":
                os.remove(path(b, "IMG_00001.JPG") + end)
        s.assertEqual(sidecars(b), [os.path.relpath(path(b, "IMG_00001.JPG.xmp"), b.dir)])

    def test_companions(s):
        """The video of a Live Photo has no file of its own."""
        b = s.box([note(photo(1, 9, "A.HEIC", live=5), True)], live_photos=True)
        b.run()
        s.assertEqual([os.path.basename(x) for x in sidecars(b)], ["A.HEIC.xmp"])

    def test_removed_from_an_album(s):
        p, q = photo(1, 9), photo(2, 9)
        b = s.box([p, q], {"A": album("A", [p, q]), "B": album("B", [p])})
        b.run()
        b.svc.albums["B"].p = [q]
        b.svc.albums["B"].photo_count = 1
        b.run()
        lib = lambda i: read(b.dir + "/" + next(x for x in sidecars(b) if x.startswith("Photostream") and "%d.JPG" % i in x))
        s.assertEqual((lib(1)[3], lib(2)[3]), (["A"], ["A", "B"]))
        # Apple reports more than it lists: nobody knows who is still in it
        b.svc.albums["A"].p, b.svc.albums["A"].photo_count = [], 50
        b.run()
        s.assertEqual((lib(1)[3], lib(2)[3]), (["A"], ["A", "B"]))

    def test_unreadable_album(s):
        """Neither Apple's count nor the list: the album stays in the file."""
        p = photo(1, 9)
        b = s.box([p], {"A": album("A", [p]), "F": album("F", [], kind="folder")})
        b.run()
        a, file = b.svc.albums["A"], path(b, "IMG_00001.JPG.xmp")
        def broken(**k):
            raise RuntimeError("BAD_REQUEST")
        a.photos, a.photo_count = broken, 0
        with mock.patch.object(se.time, "sleep"):
            b.run()
        s.assertEqual(read(file)[3], ["A"])
        del a.photos  # readable again, and the photo is not in it any more
        a.p = []
        b.run()
        s.assertEqual([x for x in sidecars(b) if x.startswith("Photostream")], [])

    def test_shared_library_album(s):
        p = photo(1, 9)
        b = Box(Svc(Album("All Photos", []), shared=Album("Shared", []), shared_albums={"F": album("Family", [p])}),
                xmp_sidecars=True, shared_library={"selected": {"All Photos": False, "F": True}})
        b.run()
        s.assertEqual([read(os.path.join(b.dir, x))[3:] for x in sidecars(b)], [(["Family"], ["Albums|Family"])])

    def test_album_not_found(s):
        """A ticked album that Apple does not list stays in the files."""
        p = photo(1, 9)
        b = s.box([p], {"A": album("A", [p])})
        b.run()
        del b.svc.albums["A"]
        b.run()
        s.assertEqual(read(path(b, "IMG_00001.JPG.xmp"))[3], ["A"])

    def test_not_after_a_stopped_run(s):
        b = s.box([note(photo(1, 9), True)])
        b.onfile = lambda u: se.request_stop(b.id)
        s.assertEqual(b.run().status, "stopped")
        s.assertEqual(sidecars(b), [])

    def test_no_local_copies(s):
        b = s.box([note(photo(1, 9), True)])
        class Up:
            keep_local = shared_albums = False
            def __init__(u, *a): pass
            def album(u, *a): pass
            def finish(u): pass
        with mock.patch.object(se, "_ImmichUploader", Up), mock.patch.object(
                cm, "get_immich_settings", lambda a: {"mode": "upload"}):
            b.run()
        s.assertEqual(sidecars(b), [])

    def test_disk_full(s):
        b = s.box([note(photo(i, 9), True) for i in range(5)])
        with mock.patch.object(xs, "_write", side_effect=OSError(28, "No space left on device")) as w:
            r = b.run()
        s.assertEqual((r.status, r.warnings, w.call_count), ("complete", ["1 XMP file(s) could not be written"], 1))
        s.assertEqual(messages.classify(r.warnings[0]), ("xmp_failed", ["1"]))

    def test_unknown_field_contents(s):
        p = photo(1, 9)
        for value in ("%%%", "AAAA", 5, None, base64.b64encode(b"\xff\xfe").decode(),
                      base64.b64encode(plistlib.dumps({"a": 1})).decode()):
            for field in ("captionEnc", "extendedDescEnc", "keywordsEnc"):
                p._asset["fields"][field] = {"value": value}
            xs.details(p)
        s.assertIsNone(xs.render((False, "", "", ()), set()))

    def test_moved_to_another_folder(s):
        b = s.box([note(photo(1, 9), True), note(photo(2, 9), True)])
        b.run()
        foreign = path(b, "IMG_00002.JPG.xmp")
        with open(foreign, "w") as f:
            f.write("mine")
        new = b.dir + "-new"
        s.assertEqual(move_engine.run_move(b.id, b.dir, new).status, "complete")
        s.assertEqual([os.path.join(b.dir, x) for x in sidecars(b)], [foreign])
        b.dir = b.cfg["target_dir"] = new
        s.assertEqual([os.path.basename(x) for x in sidecars(b)], ["IMG_00001.JPG.xmp"])


if __name__ == "__main__":
    unittest.main()
