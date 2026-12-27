"""
Tests of the Shared Albums: the classic ones (web service "sharedstreams")
and the newer ones (CloudKit zones "SharedCollection-…").

Apple's answers are made up here, in the form real accounts gave them. They
go through the real PhotosService and the real sync engine.
Run with: python3.8 -m unittest discover -s tests -v
"""

import base64, json, os, time, types, unittest
from unittest import mock

import photo_account as base
from photo_account import Album, Box, cm, photo, se, sm
import handlers.album as ha, handlers.config as hc, messages
from pyicloud_ipd.exceptions import PyiCloudAPIResponseException
from pyicloud_ipd.services import photos as ps, shared_streams as ss


def b64(text):
    return base64.b64encode(text.encode()).decode()


def post(i, name=None, size=100, kind="public.jpeg", master=None, live=0, expired=False, place=None):
    """One post of a classic Shared Album: file record and post record."""
    m = master or "m%d" % i
    link = lambda what, n: "https://x/%s%s?e=%d&s=%d" % (what, m, 1 if expired else time.time() + 9999, n)
    res = lambda what, n: {"value": {"size": 0, "fileChecksum": what + m, "downloadURL": link(what, n)}}
    f = {"filenameEnc": {"value": b64("IMG_%d.JPG" % i if name is None else name)},
         "originalCreationDate": {"value": 1700000000000 + i * 1000},
         "resOriginalRes": res("", size), "resOriginalFileSize": {"value": size},
         "resOriginalFileType": {"value": kind}, "resJPEGMedRes": res("med", 5)}
    if live:
        f.update({"resOriginalVidComplRes": res("v", live), "resOriginalVidComplFileSize": {"value": live}})
    a = {"masterRef": {"value": {"recordName": m}}, "filenameEnc": {"value": "x"}}
    if place:
        a["locationISO6709Enc"] = {"value": b64(place)}
    return ({"recordName": m, "recordType": "CPLMaster", "fields": f},
            {"recordName": "post%d" % i, "recordType": "CPLAsset", "fields": a})


class Apple:
    """The session of a PhotosService."""

    def __init__(s, streams=None, own=None, joined=None):
        s.streams = streams or {}  # id -> (name, [post()])
        s.own, s.joined = own or {}, joined or {}  # zone -> (name, [PhotoAsset])
        s.broken = set()
        s.pages = []
        s.renewed = None  # posts handed out from the second reading on

    def answer(s, data):
        return types.SimpleNamespace(json=lambda: data, status_code=200)

    def post(s, url, params=None, data=None, headers=None):
        q, last = json.loads(data), url.rsplit("/", 1)[1]
        if last in s.broken:
            raise PyiCloudAPIResponseException("Internal Server Error", 500)
        if last == "webgetalbumslist":
            assert url == "https://streams/42/sharedstreams/webgetalbumslist", url
            return s.answer({"albums": [
                {"albumguid": k, "albumctag": "tag", "albumlocation": "https://p1-sharedstreams.icloud.com/%s/" % k,
                 "attributes": {"name": n}} for k, (n, _) in s.streams.items()]})
        if last == "webgetassetcount":
            return s.answer({"albumassetcount": len(s.streams[q["albumguid"]][1])})
        if last == "webgetassets":
            o, end = int(q["offset"]), int(q["limit"])
            s.pages.append((o, end))
            posts = s.streams[q["albumguid"]][1]
            if s.renewed and (o, end) in s.pages[:-1]:
                posts = s.renewed
            # Like Apple: a file posted twice is listed twice
            return s.answer({"records": [m for m, _ in posts[o:end]] + [a for _, a in posts[o:end]]})
        return s.answer(s.cloudkit("private", last, url, q))

    def request(s, method, url, params=None, data=None, headers=None):
        return s.answer(s.cloudkit("shared", url.rsplit("/", 1)[1], url, json.loads(data)))

    def cloudkit(s, db, last, url, q):
        zones = s.own if "/private/" in url else s.joined
        if url.endswith("zones/list"):
            if db + "zones" in s.broken:
                return {"error": "broken"}
            return {"zones": [{"zoneID": {"zoneName": z}} for z in ["PrimarySync", "SharedSync-1"] * (db == "private")
                              + list(zones)]}
        if last == "batch":
            q = q["batch"][0]
            return {"batch": [{"records": [{"fields": {"itemCount": {"value": len(zones[q["zoneID"]["zoneName"]][1])}}}]}]}
        name, photos = zones[q["zoneID"]["zoneName"]]
        if last == "lookup":
            if q["records"][0]["recordName"] == "cloudkit.zoneshare":
                return {"records": [{"recordName": "cloudkit.zoneshare", "fields": {"cloudkit.title": {"value": name}}}]}
            ids = [r["recordName"] for r in q["records"]]
            return {"records": [p._master for p in photos if p.id in ids]}
        start = [f["fieldValue"]["value"] for f in q["query"].get("filterBy", []) if f["fieldName"] == "startRank"]
        got = photos[start[0] if start else 0:]
        return {"records": [dict(r, recordType=t) for p in got
                            for r, t in ((p._master, "CPLMaster"),
                                         (dict(p._asset, fields=dict(p._asset["fields"], masterRef={
                                             "value": {"recordName": p.id}})), "CPLAsset"))]}


class Svc(base.Svc):
    def __init__(s, apple, albums=None):
        super().__init__(Album("All Photos", []), albums)
        s.real = ps.PhotosService("https://ck", apple, {"dsid": "42"}, shared_streams_url="https://streams")

    shared_albums = property(lambda s: s.real.shared_albums)

    def refresh_albums(s):
        s.real.refresh_albums()


def files(b):
    return {os.path.relpath(os.path.join(d, n), b.dir): os.stat(os.path.join(d, n)).st_size
            for d, _, names in os.walk(b.dir) for n in names}


class SharedTest(unittest.TestCase):
    def setUp(s):
        p = mock.patch.object(ps, "_RawSession", types.SimpleNamespace(request=lambda ses, *a, **k: ses.request(*a, **k)))
        p.start()
        s.addCleanup(p.stop)

    def box(s, apple, on, albums=None, selected=None, **cfg):
        return Box(Svc(apple, albums), selected=dict({"All Photos": False}, **(selected or {})),
                   shared_albums={"selected": {k: True for k in on}}, **cfg)

    def test_all_kinds(s):
        """Own and joined ones, read from the right database."""
        apple = Apple({"g1": ("Classic", [post(1)])},
                      {"SharedCollection-A": ("Own", [photo(5, 7, zone="A")])},
                      {"SharedCollection-B": ("Joined", [photo(6, 8, zone="B")])})
        b = s.box(apple, ["g1", "SharedCollection-A", "SharedCollection-B"])
        p = b.run()
        s.assertEqual((p.status, p.failed_photos, p.warnings, p.total_photos), ("complete", 0, [], 3))
        s.assertEqual(files(b), {"Shared Albums/Classic/IMG_1.JPG": 100, "Shared Albums/Own/IMG_00005.JPG": 7,
                                 "Shared Albums/Joined/IMG_00006.JPG": 8})
        b.run()
        s.assertEqual(b.get, 0)

    def test_nothing_ticked(s):
        s.assertEqual(base.SYNC_CONFIG("none")["shared_albums"], {"selected": {}})
        apple = Apple({"g1": ("Classic", [post(1)])})
        apple.broken = {"webgetalbumslist"}  # not even asked for
        b = s.box(apple, [])
        s.assertEqual((b.run().warnings, files(b)), ([], {}))

    def test_account_without_the_classic_service(s):
        svc = ps.PhotosService("https://ck", Apple(own={"SharedCollection-A": ("Own", [])}), {"dsid": "42"})
        s.assertEqual([a.name for a in svc.shared_albums.values()], ["Own"])

    def test_names_follow_the_file_type(s):
        for name, kind, want in (
                ("A.DNG", "public.jpeg", "A.JPG"), ("A.heic", "public.jpeg", "A.JPG"), ("A.jpeg", "public.jpeg", "A.jpeg"),
                ("A.jpg", "public.jpeg", "A.jpg"), ("A.JPG", "public.heic", "A.HEIC"), ("A.mp4", "public.mpeg-4", "A.mp4"),
                ("A", "public.jpeg", "A.JPG"), ("Trip 12.5", "public.jpeg", "Trip 12.5.JPG"), ("A.xyz", "new.type", "A.xyz"),
                ("", "public.jpeg", "IMG_aB12.JPG")):
            s.assertEqual(ss._file_name(name, kind, "aB/1+2="), want)

    def test_record_like_in_the_library(s):
        a = ss.SharedStreamAlbum(Svc(Apple({"g": ("G", [
            post(1, "A.HEIC", live=50, place="+12.5000-045.2500+519.0/"), post(2, "B.MOV", kind="public.mpeg-4")])})).real,
            {"albumguid": "g", "albumlocation": "https://p1-sharedstreams.icloud.com/g/", "attributes": {"name": "G"}})
        one, two = a.photos()
        s.assertEqual((one.size, one.created, one.is_live, one.location), (100, 1700000001000, True, (12.5, -45.25)))
        v = ps.LiveVideoAsset(one._master, one._asset)
        s.assertEqual((v.size, v.created, v.filename), (50, 1700000001000, "A.MOV"))
        s.assertEqual((two.filename, two.item_type, two.location, bool(two.thumb_url)), ("B.MP4", "public.mpeg-4", None, True))
        s.assertEqual([p.id for p in a.photos(1, 0, "DESCENDING")], ["m2"])

    def test_live_photo(s):
        b = s.box(Apple({"g": ("G", [post(1, "A.HEIC", live=50)])}), ["g"], live_photos=True)
        b.run()
        s.assertEqual(files(b), {"Shared Albums/G/A.JPG": 100, "Shared Albums/G/A.MOV": 50})
        s.assertEqual(int(os.stat(b.dir + "/Shared Albums/G/A.MOV").st_mtime), 1700000001)

    def test_long_album(s):
        """Read page by page, forwards, although it is longer than 1000."""
        apple = Apple({"g": ("G", [post(i) for i in range(1050)])})
        b = s.box(apple, ["g"])
        p = b.run()
        s.assertEqual((len(files(b)), p.synced_photos, p.failed_photos, p.warnings), (1050, 1050, 0, []))
        s.assertEqual([x for x in apple.pages if x[1] - x[0] > 100], [])
        s.assertEqual(sorted(o for o, _ in apple.pages if o <= 1000)[-11:], list(range(0, 1001, 100)))

    def test_posted_twice(s):
        """One file, and no warning about a list that is too short."""
        posts = [post(i, master="m%d" % (i % 60)) for i in range(120)]
        b = s.box(Apple({"g": ("G", posts)}), ["g"])
        for _ in range(2):
            p = b.run()
            s.assertEqual((len(files(b)), p.warnings, p.synced_photos + p.skipped_photos, p.total_photos), (60, [], 120, 120))

    def test_same_name_from_different_people(s):
        posts = [post(1, "A.HEIC", 11), post(2, "A.JPG", 22)]
        apple = Apple({"g": ("G", posts), "h": ("G", [post(4, "A.JPG", 44)])})
        b = s.box(apple, ["g"])
        b.run()
        posts.append(post(3, "a.jpg", 33))  # posted later
        b.cfg["shared_albums"]["selected"]["h"] = True  # another album of that name
        p = b.run()
        s.assertEqual((sorted(files(b).values()), p.warnings), ([11, 22, 33, 44], []))
        b.run()
        s.assertEqual(b.get, 0)

    def test_same_name_in_other_case(s):
        """Extensions are corrected in capitals: a.HEIC becomes a.JPG."""
        b = s.box(Apple({"g": ("G", [post(1, "a.HEIC", 11), post(2, "a.jpg", 22), post(3, "A.DNG", 33)])}), ["g"])
        p = b.run()
        s.assertEqual((sorted(files(b).values()), p.warnings, p.synced_photos), ([11, 22, 33], [], 3))
        s.assertEqual(len({n.lower() for n in files(b)}), 3)
        b.run()
        s.assertEqual(b.get, 0)

    def test_foreign_file_is_kept(s):
        b = s.box(Apple({"g": ("G", [post(1, "A.JPG")])}), ["g"])
        os.makedirs(b.dir + "/Shared Albums/G")
        with open(b.dir + "/Shared Albums/G/A.JPG", "w") as f:
            f.write("mine")
        p = b.run()
        s.assertEqual(files(b), {"Shared Albums/G/A.JPG": 4})
        s.assertEqual(messages.classify(p.warnings[0]), ("name_taken_foreign", ["1", "G"]))

    def test_own_album_of_the_same_name(s):
        b = s.box(Apple({"g": ("Trip", [post(1, "A.JPG")])}), ["g"],
                  {"Trip": Album("Trip", [photo(1, 9, "A.JPG")])}, {"Trip": True})
        b.run()
        s.assertEqual(files(b), {"Albums/Trip/A.JPG": 9, "Shared Albums/Trip/A.JPG": 100})
        s.assertEqual((len(sm.get_synced_ids(b.id, "Trip")), len(sm.get_synced_ids(b.id, "g"))), (1, 1))

    def test_error_in_the_middle(s):
        apple = Apple({"g": ("G", [post(i) for i in range(500)])})
        b = s.box(apple, ["g"])
        real = apple.post
        def fail(url, **k):
            if url.endswith("webgetassets") and int(json.loads(k["data"])["offset"]) >= 400:
                raise PyiCloudAPIResponseException("Bad Request", 400)
            return real(url, **k)
        apple.post = fail
        with mock.patch.object(se.time, "sleep"):
            p = b.run()
        s.assertEqual(len(files(b)), 400)
        s.assertIn("G: the photo list could not be read completely", p.warnings)

    def test_answer_without_records(s):
        apple = Apple({"g": ("G", [post(1)])})
        album = Svc(apple).shared_albums["g"]
        apple.answer = lambda data: types.SimpleNamespace(json=lambda: {})
        for ask in (album.photos, lambda: album.photo_count):
            s.assertRaises(PyiCloudAPIResponseException, ask)

    def test_expired_link(s):
        """The page the photo is on is read again."""
        apple = Apple({"g": ("G", [post(i, expired=i in (3, 150), live=9) for i in range(160)])})
        apple.renewed = [post(i, live=9) for i in range(160)]
        b = s.box(apple, ["g"], live_photos=True)
        p = b.run()
        s.assertEqual((p.failed_photos, p.synced_photos, len(files(b))), (0, 160, 320))
        s.assertEqual(sorted(apple.pages), [(0, 100), (0, 100), (100, 200), (100, 200)] + [(160, 260)])

    def test_expired_link_in_a_joined_album(s):
        old = photo(1, 7)
        old._master["fields"]["resOriginalRes"]["value"]["downloadURL"] = "https://x/old?e=1&s=7"
        apple = Apple(joined={"SharedCollection-B": ("J", [old])})
        real = apple.cloudkit
        def renewed(db, last, url, q):
            if last == "lookup" and q["records"][0]["recordName"] == "r1":
                s.assertIn("/shared/", url)
                return {"records": [photo(1, 7)._master]}
            return real(db, last, url, q)
        apple.cloudkit = renewed
        b = s.box(apple, ["SharedCollection-B"])
        s.assertEqual((b.run().failed_photos, len(files(b))), (0, 1))

    def test_unreadable_list_and_missing_album(s):
        """The rest is synced, the tick stays, the user is told."""
        apple = Apple({"g": ("G", [post(1)])}, own={})
        b = s.box(apple, ["g", "gone"], {"A": Album("A", [photo(1, 9)])}, {"A": True})
        os.makedirs(cm.get_account_dir(b.id), exist_ok=True)
        ha._save_cache(b.id, {"names": {"sa:gone": "Summer"}})
        p = b.run()
        s.assertEqual((p.status, p.warnings, len(files(b))), ("complete", ["Shared album not found in iCloud: Summer"], 2))
        for broken in ("webgetalbumslist", "sharedzones"):
            apple.broken = {broken}
            p = b.run()
            s.assertEqual((p.status, len(p.warnings)), ("complete", 1))
            s.assertEqual(messages.classify(p.warnings[0])[0], "shared_albums_unreadable")
        s.assertEqual(b.cfg["shared_albums"]["selected"], {"g": True, "gone": True})

    def test_immich_gets_the_name(s):
        apple = Apple({"g": ("Trip", [post(1)])})
        b = s.box(apple, ["g"])
        calls = []
        class Up:
            keep_local = shared_albums = True
            def __init__(u, *a): pass
            def album(u, *a): calls.append(a)
            def finish(u): pass
        with mock.patch.object(se, "_ImmichUploader", Up), mock.patch.object(
                cm, "get_immich_settings", lambda a: {"mode": "upload"}):
            b.run()
        s.assertEqual([(c[0], c[1], c[3]) for c in calls], [("g", "shared_albums", "Trip")])
        u = se._ImmichUploader.__new__(se._ImmichUploader)
        u.account_id, u.client = b.id, mock.Mock()
        u.client.find_album.return_value = None
        u.client.create_album.return_value = "id1"
        with mock.patch.object(sm, "immich_album_missing", lambda *a: [("m1", "asset")]):
            u._album_membership("g", "Trip")
        u.client.create_album.assert_called_once_with("Trip")

    def test_not_to_immich_by_default(s):
        """They stay on the NAS, even if everything else is deleted after the
        upload, and also the copy of a photo that is in the library too."""
        s.assertIs(cm.get_immich_settings("none")["upload_shared_albums"], False)
        same = photo(1, 100)
        same._master["recordName"] = "m1"
        same._master["fields"]["resOriginalRes"]["value"]["fileChecksum"] = "m1"
        same._parse()
        b = s.box(Apple({"g": ("G", [post(1), post(2)])}), ["g"], selected={"All Photos": True})
        b.svc.full_library = Album("All Photos", [same])
        client = mock.Mock()
        client.bulk_upload_check.side_effect = lambda rows: {}
        client.upload.side_effect = lambda path, *a, **k: ("i" + os.path.basename(path), "created")
        client.asset_location.return_value = (True, 1, 1)
        client.find_album.return_value, client.create_album.return_value = None, "album"
        settings = {"mode": "upload", "url": "http://x", "api_key_enc": "x", "keep_local_copy": False}
        import immich_client
        with mock.patch.object(cm, "get_immich_settings", lambda a: settings), \
                mock.patch.object(cm, "decrypt_secret", lambda *a: "k"), \
                mock.patch.object(immich_client, "ImmichClient", lambda *a: client):
            for _ in range(2):
                p = b.run()
                s.assertEqual((p.status, p.warnings), ("complete", []))
                s.assertEqual(sorted(files(b)), ["Shared Albums/G/IMG_1.JPG", "Shared Albums/G/IMG_2.JPG"])
                s.assertEqual(client.upload.call_count, 1)
            s.assertEqual(b.get, 0)
            client.create_album.assert_not_called()
            settings["upload_shared_albums"] = True
            p = b.run()
            s.assertEqual((p.status, p.warnings, files(b), client.upload.call_count), ("complete", [], {}, 2))

    def test_albums_tab(s):
        cm.get_sync_config = base.SYNC_CONFIG
        apple = Apple({"g": ("Trip", [post(1), post(2)])}, {"SharedCollection-A": ("Own", [photo(5, 7)])})
        b = s.box(apple, [])
        def call(**kw):
            params = types.SimpleNamespace(getvalue=lambda k, d="": dict(kw, account_id=b.id).get(k, d))
            svc = Svc(apple)
            with mock.patch.object(ha, "_get_authenticated_client", lambda p: (
                    types.SimpleNamespace(api=types.SimpleNamespace(photos=svc)), None)):
                return (hc if kw["action"] in ("set_album", "reset_defaults") else ha).handle(params)
        def tree(action):
            r = call(action=action)
            s.assertTrue(r["success"], r)
            s.assertNotIn("Trip", [a["name"] for a in r["data"]["albums"]])
            return [(a["key"], a["name"], a["photo_count"]) for x in r["data"]["libraries"]
                    if x["id"] == "shared_albums" for a in x["albums"]]
        s.assertEqual(tree("list"), [("SharedCollection-A", "Own", -1), ("g", "Trip", -1)])
        s.assertEqual(call(action="count", album="g", library="shared_albums")["data"]["photo_count"], 2)
        r = call(action="photos", album="g", library="shared_albums", limit="1", offset="1")
        s.assertEqual([p["filename"] for p in r["data"]["photos"]], ["IMG_2.JPG"])
        want = [("SharedCollection-A", "Own", -1), ("g", "Trip", 2)]
        s.assertEqual((tree("list"), tree("cached")), (want, want))
        s.assertTrue(call(action="set_album", album="g", library="shared_albums", enabled="true")["success"])
        c = cm.get_sync_config(b.id)
        s.assertEqual((c["shared_albums"]["selected"], "g" in c["albums"]["selected"]), ({"g": True}, False))
        call(action="reset_defaults")
        s.assertEqual(cm.get_sync_config(b.id)["shared_albums"]["selected"], {"g": True})
        apple.broken = {"webgetalbumslist"}  # the last known ones stay
        s.assertEqual(tree("list"), want)
        apple.broken, apple.streams = set(), {}  # gone, but ticked: can be unticked
        s.assertEqual(tree("list"), want)
        call(action="set_album", album="g", library="shared_albums", enabled="false")
        s.assertEqual((tree("list"), tree("cached")), (want[:1], want[:1]))


if __name__ == "__main__":
    unittest.main()
