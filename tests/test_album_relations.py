"""
Tests of the photos of the Shared Library in personal albums. Apple's answers
are made up in the form a real account gave them.

Run with: python3.8 -m unittest discover -s tests -v
"""

import json, os, types, unittest
from unittest import mock

from photo_account import Box, cm, photo, se
import album_relations as ar, handlers.album as ha, messages
from pyicloud_ipd.services import photos as ps


def files(b):
    return sorted(os.path.relpath(os.path.join(d, n), b.dir) for d, _, names in os.walk(b.dir) for n in names)


class Library:
    """The session of a PhotosService: a main and a Shared Library.

    primary, shared: {photo number: album names}; every photo is asset a<n>
    with master r<n>."""

    def __init__(s, primary, shared, private_db=True):
        s.primary, s.shared, s.private_db = primary, shared, private_db
        s.log = []  # (rn, active) of the relations, a sync token is a position in it
        s.page, s.changes, s.lookups = 3, 0, []
        s.break_at = s.break_lookup = None
        s.expired = set()
        s.hidden, s.trash = set(), set()
        s.both = set()  # photos of the Shared Library the main library counts and lists too
        s.uncounted = 0  # Apple counts that many more than it lists
        s.moved, s.lost = set(), set()  # records of the main library that are not listed: empty ones, photos
        for photos in (primary, shared):
            for n, names in (photos or {}).items():
                s.log += [("a%d-IN-%s" % (n, a), True) for a in names]

    def post(s, url, params=None, data=None, headers=None):
        d = s.answer(url, json.loads(data))
        return types.SimpleNamespace(json=lambda: d, status_code=200)

    def request(s, method, url, **k):
        return s.post(url, data=k["data"])

    def records(s, n):
        p = photo(n, 10 + n)
        a = dict(p._asset, recordName="a%d" % n, recordType="CPLAsset")
        a["fields"] = dict(a["fields"], masterRef={"value": {"recordName": p.id}}, assetDate={"value": 1000 + n},
                           isDeleted={"value": int(n in s.trash)}, isHidden={"value": int(n in s.hidden)})
        return dict(p._master, recordType="CPLMaster"), a

    def answer(s, url, q):
        if url.endswith("zones/list"):
            return {"zones": [{"zoneID": {"zoneName": z}} for z in ["PrimarySync"] * ("/private/" in url)
                              + ["SharedSync-1"] * (s.shared is not None and s.private_db == ("/private/" in url))]}
        if url.endswith("changes/zone"):
            zone = q["zones"][0]
            assert zone["zoneID"]["zoneName"] == "PrimarySync"
            s.changes += 1
            start = zone.get("syncToken")
            if start in s.expired:
                return {"zones": [{"serverErrorCode": "BAD_REQUEST", "reason": "Unknown sync continuation type"}]}
            start = int(start or 0)
            if s.break_at is not None and start >= s.break_at:
                return {"zones": [{"serverErrorCode": "TRY_AGAIN_LATER"}]}
            end = min(len(s.log), start + s.page)
            return {"zones": [{"syncToken": str(end), "moreComing": end < len(s.log), "records": [
                {"recordName": rn, "recordType": "CPLContainerRelation", "fields": {}} if on
                else {"recordName": rn, "deleted": True} for rn, on in s.log[start:end]]}]}
        if url.endswith("batch"):
            album = q["batch"][0]["query"]["filterBy"]["fieldValue"]["value"][0].split(":")[-1]
            return {"batch": [{"records": [{"fields": {"itemCount": {"value": len(s.of(album)) + s.uncounted}}}]}]}
        zone = q["zoneID"]["zoneName"]
        if url.endswith("lookup"):
            names = [r["recordName"] for r in q["records"]]
            s.lookups.append((zone, len(names)))
            assert zone != "SharedSync-1" or s.private_db == ("/private/" in url)
            if s.break_lookup:
                return {"records": [{"recordName": n, "serverErrorCode": "TRY_AGAIN_LATER"} for n in names]}
            found = {r["recordName"]: r for n in (s.shared if zone == "SharedSync-1" else [*s.primary, *s.lost])
                     for r in s.records(n)}
            if zone != "SharedSync-1":
                found.update({"a%d" % n: {"recordName": "a%d" % n, "recordType": "CPLAsset", "fields": {
                    "isSparsePrivateRecord": {"value": 1}}} for n in s.moved})
            return {"records": [found.get(n, {"recordName": n, "serverErrorCode": "NOT_FOUND"}) for n in names]}
        if q["query"]["recordType"] == "CPLAlbumByPositionLive":
            names = sorted({rn.split("-IN-")[1] for rn, _ in s.log}) if not q["query"].get("filterBy") else []
            return {"records": [{"recordName": a, "fields": {"albumName": {"value": a}}} for a in names]}
        f = {x["fieldName"]: x["fieldValue"]["value"] for x in q["query"]["filterBy"]}
        got, at = s.of(f["parentId"]), f["startRank"]
        got = got[at:at + 2] if f["direction"] == "ASCENDING" else got[max(0, at - 1):at + 1][::-1]
        return {"records": [r for n in got for r in s.records(n)]}

    def of(s, album):
        return [n for n, names in sorted(s.primary.items()) if album in names] + [
            n for n in sorted(s.both) if album in s.shared[n]]


class LibrarySvc(ps.PhotosService):
    def __init__(s, session):
        super().__init__("https://ck", session, {"dsid": "42"}, shared_streams_url=None)

    full_library = None


class SharedPhotosTest(unittest.TestCase):
    def setUp(s):
        for p in (mock.patch.object(ps, "_RawSession", types.SimpleNamespace(
                      request=lambda ses, m, u, **k: ses.request(m, u, **k))),
                  mock.patch.object(ar.time, "sleep", lambda t: None)):
            p.start()
            s.addCleanup(p.stop)

    def box(s, session, *on):
        b = Box(LibrarySvc(session), selected=dict({"All Photos": False}, **{a: True for a in on}),
                shared_library={"selected": {"All Photos": False}})
        os.makedirs(cm.get_account_dir(b.id), exist_ok=True)
        return b

    def numbers(s, b, album):
        return sorted(int(f[-9:-4]) for f in files(b) if "/%s/" % album in "/" + f)

    def test_shared_and_mixed_albums(s):
        for private_db in (True, False):
            lib = Library({1: ["Mix"], 2: ["Own"], 3: ["Mix"]}, {4: ["Mix", "RAW"], 5: ["RAW"], 6: []}, private_db)
            b = s.box(lib, "Mix", "RAW", "Own")
            p = b.run()
            s.assertEqual((p.status, p.failed_photos, p.warnings, p.total_photos), ("complete", 0, [], 6))
            s.assertEqual([s.numbers(b, a) for a in ("Mix", "RAW", "Own")], [[1, 3, 4], [4, 5], [2]])
            b.run()
            s.assertEqual(b.get, 0)

    def test_only_changes_are_read_again(s):
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 12)})
        b = s.box(lib, "A")
        shown, real = [], lib.answer
        def answer(url, q):
            if url.endswith("changes/zone"):
                shown.append([messages.classify(w)[0] for w in se.SyncProgress.load(b.id).warnings])
            return real(url, q)
        lib.answer = answer
        s.assertEqual(b.run().warnings, [])
        s.assertEqual(shown, [["album_relations_reading"]] * 4)  # told only meanwhile
        s.assertEqual((lib.changes, s.numbers(b, "A")), (4, list(range(1, 12))))
        lib.shared[20] = ["A"]
        lib.log += [("a20-IN-A", True), ("a2-IN-A", False)]
        p = b.run()
        s.assertEqual((lib.changes, p.total_photos, p.warnings), (5, 11, []))
        s.assertIn(20, s.numbers(b, "A"))
        lib.expired = {"13"}
        p = b.run()
        s.assertEqual((lib.changes, p.total_photos, p.warnings), (11, 11, []))

    def test_long_reading_is_not_taken_for_a_crash(s):
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 40)})
        b = s.box(lib, "A")
        file = os.path.join(cm.get_account_dir(b.id), "sync_progress.json")
        ages, real, now = [], lib.answer, [se.time.time()]
        def answer(url, q):
            if url.endswith("changes/zone"):
                ages.append(now[0] - os.stat(file).st_mtime)
                now[0] += 400
            return real(url, q)
        lib.answer = answer
        save = se.SyncProgress.save
        def stamped(p):
            save(p)
            if os.path.exists(file):
                os.utime(file, (now[0], now[0]))
        with mock.patch.object(se.time, "time", lambda: now[0]), mock.patch.object(se.SyncProgress, "save", stamped):
            s.assertEqual(b.run().status, "complete")
        s.assertGreater(len(ages), 10)
        s.assertLess(max(ages), se._STALE_PROGRESS_SECONDS)

    def test_interrupted_reading(s):
        """Not the same as an empty album: a warning, and the next run goes on."""
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 12)})
        lib.break_at = 6
        b = s.box(lib, "A")
        p = b.run()
        s.assertEqual(p.status, "complete")
        s.assertEqual([messages.classify(w) for w in p.warnings], [("album_shared_photos", ["1"])])
        lib.break_at, lib.changes = None, 0
        p = b.run()
        s.assertEqual((p.warnings, lib.changes, s.numbers(b, "A")), ([], 2, list(range(1, 12))))
        lib.break_lookup = True  # the photos of the main library are still synced
        lib.primary[30] = ["A"]
        lib.log.append(("a30-IN-A", True))
        p = b.run()
        s.assertEqual([messages.classify(w) for w in p.warnings], [("album_shared_photos", ["1"])])
        s.assertEqual((p.total_photos, s.numbers(b, "A")), (2, [*range(1, 12), 30]))

    def test_nothing_to_read(s):
        """No Shared Library or no album ticked: no additional requests."""
        for lib, on in ((Library({1: ["A"]}, None), ["A"]), (Library({1: ["A"]}, {2: ["A"]}), [])):
            b = s.box(lib, *on)
            s.assertEqual((b.run().warnings, lib.changes, lib.lookups), ([], 0, []))
        lib = Library({1: ["A"]}, {2: []})
        b = s.box(lib, "A")
        lib.uncounted = 5  # says nothing about photos of the Shared Library
        b.run()
        s.assertEqual((lib.changes, lib.lookups), (1, [("SharedSync-1", 1)]))
        b.run()
        s.assertEqual((lib.changes, lib.lookups), (2, [("SharedSync-1", 1)]))

    def test_count_includes_moved_photos(s):
        lib = Library({1: ["A"]}, {2: ["A"], 3: ["A"]})
        lib.uncounted = 9
        b = s.box(lib, "A")
        b.run()
        s.assertEqual(s.numbers(b, "A"), [1, 2, 3])

    def test_hidden_and_deleted(s):
        lib = Library({}, {1: ["A"], 2: ["A"], 3: ["A"]})
        lib.hidden, lib.trash = {1}, {2}
        b = s.box(lib, "A")
        s.assertEqual((b.run().total_photos, s.numbers(b, "A")), (1, [3]))

    def test_known_photos_are_not_looked_up_again(s):
        lib = Library({1: ["A"]}, {n: ["A"] for n in range(2, 22)})
        b = s.box(lib, "A")
        looked = []
        real = LibrarySvc.find_shared_library_assets
        def find(svc, names, on_page=None):
            looked.append(len(names))
            return real(svc, names, on_page)
        with mock.patch.object(LibrarySvc, "find_shared_library_assets", find):
            def run():
                looked.clear()
                p = b.run()
                s.assertEqual(p.warnings, [])
                return looked[:], p.total_photos
            s.assertEqual(run(), ([21], 21))
            s.assertEqual(run(), ([0], 21))
            lib.shared[30] = ["A"]
            lib.log.append(("a30-IN-A", True))
            s.assertEqual(run(), ([1], 22))
            lib.trash = set(range(2, 12))  # noticed while syncing, not reported as missing
            s.assertEqual(run(), ([0], 22))
            s.assertEqual(run(), ([0], 12))
            lib.trash = {12}
            later = se.time.time() + ar.CHECK_AGAIN + 9
            with mock.patch.object(ar.time, "time", lambda: later):
                s.assertEqual(run(), ([22], 21))  # all again: ten are back, one is gone
                del lib.primary[1]
                lib.shared[1] = ["A"]  # moved to the Shared Library
                s.assertEqual(run(), ([2], 21))

    def test_stop_while_looking_up(s):
        lib = Library({}, {n: ["A"] for n in range(1, 9)})
        svc = LibrarySvc(lib)
        b = s.box(lib, "A")
        s.assertEqual(ar.prepare(b.id, svc, [svc.albums["A"]], lambda: bool(lib.changes >= 3)), [])
        s.assertEqual(lib.lookups, [])

    def test_big_album_apple_counts_wrong(s):
        lib = Library({n: ["A"] for n in range(1, 30)}, {n: ["A"] for n in range(100, 1200)})
        lib.uncounted, lib.page = 60, 500
        b = s.box(lib, "A")
        # those only in the count are not in the relations either: look up all the same
        lib.log += [("x%d-IN-A" % n, True) for n in range(70)]
        s.assertEqual(b.run().status, "complete")
        s.assertEqual(s.numbers(b, "A"), [*range(1, 30), *range(100, 1200)])

    def test_paging(s):
        lib = Library({n: ["A"] for n in range(5)}, {n: ["A"] for n in range(10, 17)})
        svc = LibrarySvc(lib)
        album = svc.albums["A"]
        album.shared_assets = svc.find_shared_library_assets(["a%d" % n for n in range(20)])
        want = [*range(10, 17), *range(5)]
        s.assertEqual(album.photo_count, 12)
        for limit in (1, 3, 5, 100):
            for direction, at, step in (("ASCENDING", 0, 1), ("DESCENDING", 11, -1)):
                got = []
                while at >= 0:
                    page = album.photos(limit=limit, offset=at, direction=direction)
                    if not page:
                        break
                    s.assertLessEqual(len(page), limit)
                    got += [int(p.id[1:]) for p in page]
                    at += step * len(page)
                s.assertEqual(got[::step], want, (limit, direction))

    def test_links_are_renewed_in_the_right_zone(s):
        lib = Library({1: ["A"]}, {2: ["A"]})
        svc = LibrarySvc(lib)
        album = svc.albums["A"]
        album.shared_assets = [("a2", "r2")]
        photos = album.photos()+ album.photos(offset=1)
        lib.lookups.clear()
        s.assertEqual(set(album.refresh_urls(photos)), {"r1", "r2"})
        s.assertEqual(sorted(lib.lookups), [("PrimarySync", 1), ("SharedSync-1", 1)])

    def test_albums_tab_reads_nothing_new(s):
        lib = Library({1: ["A"]}, {2: ["A"], 3: ["A"]})
        b = s.box(lib, "A")
        b.run()
        lib.changes = 0
        album = ha._find_album(b.id, LibrarySvc(lib), "A")
        s.assertEqual((album.photo_count, len(album.photos(limit=2)), lib.changes), (3, 2, 0))

    def test_shared_photos_apple_counts_too(s):
        """Listed by both libraries, or only counted: neither counts twice."""
        for own, both, uncounted in ((26, 48, 0), (0, 0, 16), (0, 16, 0), (3, 2, 4)):
            shared = both + uncounted
            lib = Library({n: ["A"] for n in range(own)}, {n: ["A"] for n in range(100, 100 + shared)})
            lib.both, lib.uncounted = set(range(100, 100 + both)), uncounted
            b = s.box(lib, "A")
            p = b.run()
            s.assertEqual((p.total_photos, len(files(b)), p.warnings), (own + shared,) * 2 + ([],))
            svc = LibrarySvc(lib)
            seen, at = [], 0
            with mock.patch.object(ha, "_get_authenticated_client", lambda p: (
                    types.SimpleNamespace(api=types.SimpleNamespace(photos=svc)), None)):
                while True:
                    params = dict(action="photos", account_id=b.id, album="A", limit="10", offset=str(at))
                    d = ha.handle(types.SimpleNamespace(getvalue=lambda k, x="": params.get(k, x)))["data"]
                    s.assertEqual((d["total"], d["end"], d["repeats"]), (own + shared, own + 2 * shared, True))
                    if not d["photos"]:
                        break
                    seen += [x["id"] for x in d["photos"]]
                    at += d["count"]
            s.assertEqual((len(seen), len(set(seen))), (own + shared + both, own + shared))

    def test_count_without_all_relations(s):
        """Not read completely: they say nothing about the number of photos."""
        album = LibrarySvc(Library({1: ["A"]}, {2: ["A"]})).albums["A"]
        state = {"complete": False, "albums": {"A": ["a2"]}, "shared": {"A": {"found": [["a2", "r2"]]}}}
        ar._apply(state, album)
        s.assertEqual(album.photo_count, 2)
        state["complete"] = True  # and never below Apple's count
        album._photo_count = 5
        ar._apply(state, album)
        s.assertEqual((album.photo_count, album.positions, album.primary_count), (5, 6, 5))


if __name__ == "__main__":
    unittest.main()
