"""
Tests of deleting photos in iCloud that are saved on the NAS.

A made-up library runs through the real sync engine (see photo_account);
the files have content that matches Apple's checksum. The requests to Apple are
tested with the real PhotosService and a made-up session.
"""

import base64, hashlib, json, os, time, types, unittest
from unittest import mock

import photo_account as t

import album_relations, config_manager as cm, file_hash, free_icloud as fi, messages, sync_engine as se
from pyicloud_ipd.exceptions import PyiCloudAPIResponseException
from pyicloud_ipd.services.photos import PhotoAsset, PhotosService

DAY = 86400
OLD = {"days": 365}
_get_sync_config = cm.get_sync_config


def checksum(size):
    """Apple's checksum of a file of zeros, as the made-up download writes it."""
    return base64.b64encode(b"\1" + hashlib.sha1(file_hash._PREFIX + bytes(size)).digest()).decode()


def res(size, url="r"):
    return {"value": {"size": size, "fileChecksum": checksum(size), "downloadURL": "https://x/%s?s=%d" % (url, size)}}


def photo(i, age=1000, added=None, live=0, pair=0, edited=0, name=None, **fields):
    """Photo i, taken `age` days ago. Its files have the sizes 5000 + i, live, ..."""
    ms = lambda days: int((time.time() - days * DAY) * 1000)
    name = name or "IMG_%04d.JPG" % i
    m = {"filenameEnc": {"value": base64.b64encode(name.encode()).decode()}, "itemType": {"value": "public.jpeg"},
         "resOriginalRes": res(5000 + i, "o%d" % i)}
    a = {"assetDate": {"value": ms(age) if age is not None else 0}, "addedDate": {"value": ms(added if added is not None else age or 0)},
         "masterRef": {"value": {"recordName": "m%d" % i}}}
    if live:
        m["resOriginalVidComplRes"] = res(live, "l%d" % i)
    if pair:
        m["resOriginalAltRes"] = res(pair, "p%d" % i)
        m["resOriginalAltFileType"] = {"value": "com.adobe.raw-image"}
    if edited:
        a["resJPEGFullRes"] = res(edited, "e%d" % i)
        a["resJPEGFullFileType"] = {"value": "public.jpeg"}
    a.update({k: {"value": v} for k, v in fields.items()})
    return PhotoAsset({"recordName": "m%d" % i, "fields": m},
                      {"recordName": "a%d" % i, "recordChangeTag": "t%d" % i, "fields": a})


class Apple(t.Svc):
    """A library that can delete."""

    ZONE_ID = {"zoneName": "PrimarySync"}
    NO_ANSWER = PhotosService.NO_ANSWER
    clock = 0
    broken = None  # raised after the photos were deleted

    def __init__(s, photos, **k):
        super().__init__(t.Album("All Photos", photos), **k)
        s.requests, s.answer, s.changed = [], {}, {}

    def lookup_main_library(s, names):
        found = {}
        for p in s.full_library.p:
            p = s.changed.get(p._asset["recordName"], p)
            for r in (p._asset, p._master):
                if r and r["recordName"] in names:
                    found[r["recordName"]] = r
        return found

    def delete_assets(s, assets):
        s.requests.append(dict(assets))
        out = {name: s.answer.get(name) for name in assets}
        s.full_library.p = [p for p in s.full_library.p if out.get(p._asset["recordName"], "x") is not None]
        s.full_library.photo_count = len(s.full_library.p)
        if s.broken:
            raise s.broken
        return out

    def server_time(s):
        return time.time() + s.clock

    @property
    def left(s):
        return [p._asset["recordName"] for p in s.full_library.p]


class Base(unittest.TestCase):
    def box(s, photos, **cfg):
        s.svc = Apple(photos)
        s.b = t.Box(s.svc, **cfg)
        p = s.b.run()
        s.assertEqual(p.status, "complete")
        s.addCleanup(setattr, cm, "get_sync_config", _get_sync_config)
        return s.b

    def scan(s, rules=OLD, keep=()):
        with mock.patch.object(album_relations, "members", lambda *a: set(keep)):
            got = fi.scan(s.b.id, s.svc, s.b.dir, fi.clean_rules(rules), lambda: False)
        return got

    def delete(s, rules=OLD, stopped=lambda: False, keep=()):
        with mock.patch.object(album_relations, "members", lambda *a: set(keep)):
            return fi.delete(s.b.id, s.svc, s.b.dir, fi.clean_rules(rules), fi.load_list(s.b.id), stopped)

    def journal(s):
        with open(fi._path(s.b.id, fi.JOURNAL_FILE)) as f:
            return [json.loads(line) for line in f]

    def path(s, name):
        for folder, _dirs, files in os.walk(s.b.dir):
            if name in files:
                return os.path.join(folder, name)


class RulesTest(unittest.TestCase):
    def test_clean(s):
        good = fi.clean_rules({"days": 90})
        s.assertEqual(good, {"days": 90, "before": "", "favorites": True, "albums": {}})
        s.assertEqual(fi.clean_rules({"before": "2020-01-31", "days": 0})["before"], "2020-01-31")
        for bad in ({}, None, [], {"days": 0}, {"days": 1}, {"days": -30}, {"days": "30"}, {"before": "2020-13-01"},
                    {"before": "31.01.2020"}, {"before": "2999-01-01"}, {"days": 30, "albums": ["x"]}):
            s.assertIsNone(fi.clean_rules(bad), bad)

    def test_broken_settings_are_off(s):
        b = t.Box(Apple([]))
        s.assertFalse(fi.load_settings(b.id)["auto"])
        for text in ('{"auto": true}', '{"auto": true, "rules": {"days": 1}}', '[]', 'x', '{"auto": "yes", "rules": {"days": 30}}',
                     '{"auto": true, "rules": {"before": "2020-01-01"}}'):
            os.makedirs(cm.get_account_dir(b.id), exist_ok=True)
            with open(fi._path(b.id, fi.SETTINGS_FILE), "w") as f:
                f.write(text)
            s.assertFalse(fi.load_settings(b.id)["auto"], text)


class ScanTest(Base):
    def test_reasons(s):
        s.box([photo(1), photo(2, age=10), photo(3, added=10), photo(4, isFavorite=1), photo(5, age=None),
               photo(6, burstId="b"), photo(7, isSparsePrivateRecord=1), photo(8, adjustmentType="com.apple.photo"),
               photo(9, live=9100, resVidFullRes={"size": 1}), photo(10)])
        got = s.scan()
        s.assertEqual([c.asset for c in fi.load_list(s.b.id)], ["a1", "a10"])
        s.assertEqual((got["count"], got["library"], got["size"]), (2, 10, 5001 + 5010))
        s.assertEqual(got["kept"], {"recent": 2, "favorite": 1, "no_date": 1, "special": 3, "shared": 1})
        s.assertEqual(s.svc.requests, [])

    def test_favorites_only_if_wanted(s):
        s.box([photo(1, isFavorite=1)])
        s.assertEqual(s.scan({"days": 365, "favorites": False})["count"], 1)

    def test_companions_must_be_saved(s):
        photos = [photo(1, live=9001), photo(2, pair=9002), photo(3, edited=9003)]
        s.box(photos)
        s.assertEqual(s.scan()["kept"], {"not_saved": 3})
        s.box(photos, live_photos=True, raw_pairs=True, edited_photos=True)
        got = s.scan()
        s.assertEqual((got["count"], got["size"]), (3, 5001 + 5002 + 5003 + 9001 + 9002 + 9003))

    def test_missing_and_short_file(s):
        s.box([photo(1), photo(2), photo(3)])
        os.remove(s.path("IMG_0001.JPG"))
        os.truncate(s.path("IMG_0002.JPG"), 5)
        s.assertEqual([c.asset for c in fi.load_list(s.b.id)], [])
        s.scan()
        s.assertEqual([c.asset for c in fi.load_list(s.b.id)], ["a3"])

    def test_albums(s):
        s.box([photo(1), photo(2)])
        s.svc.albums = {"X": types.SimpleNamespace(record_name="x", album_type="user")}
        rules = {"days": 365, "albums": {"x": "X"}}
        s.assertEqual(s.scan(rules, keep={"a1"})["kept"], {"album": 1})
        with s.assertRaisesRegex(fi.Refused, "not found in iCloud: Gone"):
            s.scan({"days": 365, "albums": {"x": "X", "y": "Gone"}})
        s.svc.legacy_album_keys = None
        with s.assertRaises(fi.Refused):
            s.scan(rules)

    def test_not_possible(s):
        s.box([photo(1)])
        s.svc.clock = -2 * DAY
        with s.assertRaisesRegex(fi.Refused, "clock"):
            s.scan()
        s.svc.clock = 0
        s.b.cfg["conflict"] = "overwrite"
        with s.assertRaisesRegex(fi.Refused, "overwritten"):
            s.scan()


class DeleteTest(Base):
    def test_delete(s):
        s.box([photo(i) for i in range(1, 121)] + [photo(200, age=1)])
        s.scan()
        got = s.delete()
        s.assertEqual((got["deleted"], got["failed"], got["checked"]), (120, 0, 120))
        s.assertEqual([len(r) for r in s.svc.requests], [50, 50, 20])
        s.assertEqual(s.svc.requests[0]["a1"], "t1")
        s.assertEqual(s.svc.left, ["a200"])
        lines = s.journal()
        s.assertEqual([x["state"] for x in lines[:100]], ["asked"] * 50 + ["deleted"] * 50)
        s.assertEqual((len(lines), lines[0]["asset"], lines[0]["files"]), (240, "a1", [s.path("IMG_0001.JPG")]))
        # The files stay, also after the next sync
        s.assertEqual(s.b.run().warnings, [])
        s.assertTrue(s.path("IMG_0001.JPG"))

    def test_damaged_file_same_size(s):
        s.box([photo(1), photo(2, live=9002)], live_photos=True)
        s.scan()
        for name in ("IMG_0001.JPG", "IMG_0002.MOV"):
            with open(s.path(name), "r+b") as f:
                f.write(b"x")
        got = s.delete()
        s.assertEqual((got["deleted"], got["kept"], s.svc.requests), (0, {"not_saved": 2}, []))

    def test_changed_since_the_scan(s):
        s.box([photo(i) for i in range(1, 7)])
        s.scan()
        s.svc.changed = {"a1": photo(1, isFavorite=1), "a2": photo(2, isDeleted=1), "a3": photo(3, edited=9003),
                         "a4": photo(4, isHidden=1)}
        s.svc.full_library.p = s.svc.full_library.p[:-1]
        got = s.delete(keep={"a5"})
        s.assertEqual((got["deleted"], got["kept"]), (1, {"favorite": 1, "gone": 3, "not_saved": 1}))
        s.assertEqual(list(s.svc.requests[0]), ["a5"])

    def test_keep_album_added_since(s):
        s.box([photo(1), photo(2)])
        s.svc.albums = {"X": types.SimpleNamespace(record_name="x", album_type="user")}
        rules = {"days": 365, "albums": {"x": "X"}}
        s.scan(rules)
        s.assertEqual(s.delete(rules, keep={"a2"})["kept"], {"album": 1})
        s.assertEqual(s.svc.left, ["a2"])

    def test_duplicates_with_own_edits(s):
        """The sync saves one version of a duplicate, the other one stays."""
        one, two = photo(1), photo(1, edited=9001)
        two._asset["recordName"] = "a1b"
        s.box([one, two], edited_photos=True)
        got = s.scan()
        s.assertEqual((got["count"], got["kept"]), (1, {"not_saved": 1}))
        s.delete()
        s.assertEqual(s.svc.left, ["a1b"])

    def test_files_stay_after_the_next_sync(s):
        s.box([photo(1), photo(2, live=7001)], live_photos=True)
        s.scan()
        s.delete()
        s.assertEqual(s.svc.left, [])
        s.assertEqual((s.b.run().status, s.b.get), ("complete", 0))
        for name in ("IMG_0001.JPG", "IMG_0002.JPG", "IMG_0002.MOV"):
            s.assertTrue(os.path.isfile(s.path(name)), name)

    def test_apple_refuses(s):
        s.box([photo(i) for i in range(1, 4)])
        s.scan()
        s.svc.answer = {"a1": "CONFLICT", "a2": "TRY_AGAIN_LATER"}
        with mock.patch.object(fi.time, "sleep"):
            got = s.delete()
        s.assertEqual((got["deleted"], got["failed"], len(s.svc.requests)), (1, 2, 4))
        s.assertEqual(list(s.svc.requests[1]), ["a2"])

    def test_apple_refuses_all(s):
        s.box([photo(i) for i in range(1, 130)])
        s.scan()
        s.svc.answer = {"a%d" % i: "INTERNAL" for i in range(130)}
        with s.assertRaisesRegex(fi.Refused, "INTERNAL"):
            s.delete()
        s.assertEqual(len(s.svc.requests), 1)

    def test_unclear_answers_are_looked_up(s):
        s.box([photo(1), photo(2), photo(3)])
        s.scan()
        gone = s.svc.delete_assets

        def odd(assets):  # deletes 1 and 2, but does not say so
            gone({k: v for k, v in assets.items() if k != "a3"})
            return dict.fromkeys(assets, s.svc.NO_ANSWER)

        with mock.patch.object(s.svc, "delete_assets", odd):
            got = s.delete()
        s.assertEqual((got["deleted"], got["failed"]), (2, 1))
        s.assertEqual(fi.deleted_before(s.b.id), {"a1", "a2"})

    def test_connection_ends(s):
        s.box([photo(1)])
        s.scan()
        s.svc.broken = ConnectionError("x")
        seen = {}
        with s.assertRaises(ConnectionError):
            fi.delete(s.b.id, s.svc, s.b.dir, fi.clean_rules(OLD), fi.load_list(s.b.id), lambda: False, seen.update)
        s.assertEqual((seen["deleted"], [x["state"] for x in s.journal()]), (1, ["asked", "deleted"]))

    def test_connection_stays_away(s):
        s.box([photo(1)])
        s.scan()
        s.svc.broken = ConnectionError("x")
        with mock.patch.object(fi, "_outcome", side_effect=ConnectionError("y")), s.assertRaises(ConnectionError):
            s.delete()
        s.assertEqual([x["state"] for x in s.journal()], ["asked", "unknown"])
        s.assertEqual(fi.deleted_before(s.b.id), {"a1"})

    def test_stop(s):
        s.box([photo(i) for i in range(1, 80)])
        s.scan()
        calls = []
        got = s.delete(stopped=lambda: calls.append(1) or len(calls) > 60)
        s.assertEqual((got["deleted"], got["stopped"]), (50, True))

    def test_without_journal_nothing(s):
        s.box([photo(1)])
        s.scan()
        os.mkdir(fi._path(s.b.id, fi.JOURNAL_FILE))
        with s.assertRaises(OSError):
            s.delete()
        s.assertEqual(s.svc.requests, [])


class AutoTest(Base):
    def on(s, rules=OLD):
        rules = fi.clean_rules(rules)
        fi._update(s.b.id, scan=dict(s.scan(rules)))
        fi.save_settings(s.b.id, rules, True)

    def test_off_by_default(s):
        s.box([photo(1)])
        s.b.run()
        s.assertEqual(s.svc.requests, [])

    def test_needs_scan(s):
        s.box([photo(1)])
        with s.assertRaisesRegex(fi.Refused, "scan"):
            fi.save_settings(s.b.id, OLD, True)
        s.on()
        with s.assertRaisesRegex(fi.Refused, "scan"):
            fi.save_settings(s.b.id, {"days": 30}, True)
        with s.assertRaisesRegex(fi.Refused, "period"):
            fi.save_settings(s.b.id, {"before": "2020-01-01"}, True)
        s.assertEqual(fi.load_settings(s.b.id)["rules"]["days"], 365)
        fi._update(s.b.id, scan=dict(fi.load_state(s.b.id)["scan"], at=time.time() - 2 * DAY))
        fi.save_settings(s.b.id, OLD, True)  # it is on already
        fi.save_settings(s.b.id, OLD, False)
        with s.assertRaises(fi.Refused):
            fi.save_settings(s.b.id, OLD, True)

    def test_after_sync(s):
        s.box([photo(1), photo(2, age=5)])
        s.on()
        s.svc.full_library.p.append(photo(3, age=2000))
        p = s.b.run()
        s.assertEqual((p.status, p.warnings, s.svc.left), ("complete", [], ["a2"]))
        s.assertEqual(fi.load_state(s.b.id)["auto"]["deleted"], 2)
        s.assertTrue(s.path("IMG_0003.JPG"))

    def test_restored_photo_stays(s):
        s.box([photo(1), photo(2)])
        s.on()
        s.svc.answer = {"a2": "CONFLICT"}
        s.b.run()
        s.assertEqual(s.svc.left, ["a2"])
        s.svc.answer = {}
        s.svc.full_library.p.append(photo(1))  # "Recover" on the phone
        s.svc.full_library.photo_count = 2
        s.b.run()
        s.assertEqual(s.svc.left, ["a1"])  # a refused one is tried again
        s.assertEqual(s.scan()["kept"], {"restored": 1})

    def test_failed_download_stays(s):
        s.box([photo(1)])
        s.on()
        s.svc.full_library.p.append(photo(3, age=2000))
        s.b.fail = {"https://x/o3"}
        s.b.run()
        s.assertEqual(s.svc.left, ["a3"])

    def test_shared_library_untouched(s):
        s.box([photo(1)])
        s.on()
        s.svc.shared_library = t.Album("All Photos", [photo(5)])
        s.svc.has_shared_library = True
        s.b.run()
        s.assertEqual([list(r) for r in s.svc.requests], [["a1"]])
        s.assertEqual(len(s.svc.shared_library.p), 1)

    def test_library_not_ticked(s):
        photos = [photo(1), photo(2)]
        s.box(photos)
        s.on()
        s.b.cfg["albums"]["selected"] = {"All Photos": False}
        s.b.run()
        s.assertEqual(s.svc.left, [])

    def test_problem_is_a_warning(s):
        s.box([photo(1)])
        s.on()
        s.svc.clock = 3 * DAY
        p = s.b.run()
        s.assertEqual((p.status, messages.classify(p.warnings[0])[0]), ("complete", "free_failed"))
        s.assertEqual((s.svc.left, fi.load_state(s.b.id)["auto"]["error"]), (["a1"], "The clock of the NAS is wrong"))

    def test_time_limit(s):
        s.box([photo(1)])
        s.on()
        with mock.patch.object(fi, "MAX_SECONDS", -1):
            s.assertEqual(s.b.run().warnings, [])
        s.assertEqual(s.svc.left, ["a1"])


class HandlerTest(Base):
    def setUp(s):
        os.makedirs(os.path.join(cm.PKG_VAR, "logs"), exist_ok=True)

    def call(s, **params):
        from handlers import free_icloud as h
        params.setdefault("account_id", s.b.id)
        with mock.patch.object(h.subprocess, "Popen") as s.popen:
            return h.handle(types.SimpleNamespace(getvalue=lambda k, d="": params.get(k, d)))

    def run_now(s, what):
        with mock.patch.object(se, "_resolve_target_dir", lambda p, a=None: s.b.dir):
            fi.run(s.b.id, what)

    def test_scan_then_delete(s):
        s.box([photo(1), photo(2), photo(3, age=3)])
        s.assertEqual(s.call(action="delete", scan="1", count="1")["error"]["code"], 306)
        s.assertFalse(s.call(action="scan", rules='{"days": 5}')["success"])
        s.assertFalse(s.call(action="scan", rules='x')["success"])
        got = s.call(action="scan", rules='{"days": 365}')
        s.assertEqual((got["data"]["state"]["status"], s.popen.call_args[0][0][-1]), ("scan", "scan"))
        s.run_now("scan")
        data = s.call(action="get")["data"]
        scan = data["state"]["scan"]
        s.assertEqual((data["state"]["status"], scan["count"], data["scan_valid"]), ("idle", 2, True))
        s.assertEqual([p["name"] for p in s.call(action="list")["data"]["photos"]], ["IMG_0001.JPG", "IMG_0002.JPG"])
        # Only what was shown
        s.assertFalse(s.call(action="delete", scan=str(scan["at"]), count="3")["success"])
        s.assertTrue(s.call(action="delete", scan=str(scan["at"]), count="2")["success"])
        s.run_now("delete")
        state = s.call(action="get")["data"]["state"]
        s.assertEqual((state["status"], state["last"]["deleted"], state["scan"], s.svc.left), ("idle", 2, None, ["a3"]))
        s.assertFalse(s.call(action="delete", scan=str(scan["at"]), count="2")["success"])

    def test_new_rules_end_auto(s):
        s.box([photo(1)])
        AutoTest.on(s)
        s.call(action="scan", rules='{"days": 365}')
        s.assertTrue(fi.load_settings(s.b.id)["auto"])
        s.run_now("scan")
        s.call(action="scan", rules='{"days": 30}')
        s.assertEqual((fi.load_settings(s.b.id)["auto"], fi.load_settings(s.b.id)["rules"]["days"]), (False, 30))

    def test_not_during_a_sync(s):
        s.box([photo(1)])
        with se._account_lock(s.b.id):
            s.run_now("scan")
        state = s.call(action="get")["data"]["state"]
        s.assertEqual((state["status"], state["error_key"]), ("error", "sync_running_stop_first"))

    def test_crash_is_noticed(s):
        s.box([photo(1)])
        fi._update(s.b.id, status="delete", started_at=time.time() - 60)
        s.assertEqual(fi.load_state(s.b.id)["status"], "error")
        with fi._lock(s.b.id):
            s.assertEqual(fi.load_state(s.b.id)["status"], "delete")


class RequestTest(unittest.TestCase):
    """What is sent to Apple."""

    def service(s, answer):
        s.sent = []

        def post(url, params=None, data=None, headers=None):
            s.sent.append((url, json.loads(data)))
            if isinstance(answer, Exception):
                raise answer
            return types.SimpleNamespace(json=lambda: answer, headers={"Date": "Mon, 28 Dec 2026 12:00:00 GMT"})

        svc = PhotosService("https://a", types.SimpleNamespace(post=post), {})
        svc._primary_zone = {"zoneName": "PrimarySync"}
        return svc

    def test_delete(s):
        svc = s.service({"records": [
            {"recordName": "a", "fields": {"isDeleted": {"value": 1}}},
            {"recordName": "b", "serverErrorCode": "CONFLICT", "reason": "x"},
            {"recordName": "c", "fields": {"isDeleted": {"value": 0}}}]})
        got = svc.delete_assets({"a": "1", "b": "2", "c": "3", "d": "4"})
        s.assertEqual(got, {"a": None, "b": "CONFLICT", "c": svc.NO_ANSWER, "d": svc.NO_ANSWER})
        url, body = s.sent[0]
        s.assertEqual(url, "https://a/database/1/com.apple.photos.cloud/production/private/records/modify")
        s.assertEqual(body["zoneID"], {"zoneName": "PrimarySync"})
        s.assertEqual(body["operations"][0], {"operationType": "update", "record": {
            "recordName": "a", "recordType": "CPLAsset", "recordChangeTag": "1", "fields": {"isDeleted": {"value": 1}}}})

    def test_errors(s):
        s.assertEqual(s.service(PyiCloudAPIResponseException("x", "TRY_AGAIN_LATER")).delete_assets({"a": "1"}),
                      {"a": "TRY_AGAIN_LATER"})
        with s.assertRaises(PyiCloudAPIResponseException):
            s.service(PyiCloudAPIResponseException("x", "OTHER")).delete_assets({"a": "1"})
        s.assertEqual(s.service({"serverErrorCode": "BAD"}).delete_assets({"a": "1"}), {"a": "BAD"})

    def test_lookup(s):
        svc = s.service({"records": [{"recordName": "a", "fields": {}}, {"recordName": "b", "serverErrorCode": "NOT_FOUND"},
                                     {"recordName": "c", "deleted": True}]})
        s.assertEqual(list(svc.lookup_main_library(["a", "b", "c"])), ["a"])
        for bad in ({"error": "x"}, {"records": [{"recordName": "a", "serverErrorCode": "THROTTLED"}]}):
            with s.assertRaises(RuntimeError):
                s.service(bad).lookup_main_library(["a"])

    def test_clock(s):
        s.assertEqual(s.service({}).server_time(), 1798459200)


if __name__ == "__main__":
    unittest.main()
