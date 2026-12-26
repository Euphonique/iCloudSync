"""
Tests of the notifications and retries after a photo sync that failed.

Uses the made-up iCloud account of photo_account.
Run with: python3.8 -m unittest discover -s tests -v
"""

import os
import sys
import time
import unittest
from unittest import mock

from photo_account import SRC, Album, Box, Svc, cm, notifier, photo, se

sys.path.insert(0, os.path.join(SRC, "bin"))
import photo_outcome
import requests
import scheduler


class OutcomeTest(unittest.TestCase):
    def setUp(s):
        s.b = Box(Svc(Album("All Photos", [photo(1, 100), photo(2, 100)])))

    def kinds(s):
        found, s.b.notes = [k for k, _ in s.b.notes], []
        return found

    def breaks(s, error):
        def fail():
            raise error
        s.b.svc.refresh_albums = fail

    def wait(s, interval=6 * 3600):
        return photo_outcome.retry_after(s.b.id, interval)

    def test_failure_is_told_at_once(s):
        s.breaks(RuntimeError("boom\nmore"))
        s.assertEqual(s.b.run().status, "error")
        s.assertEqual(s.b.notes, [("photo_failed", ["a@example.com", "boom"])])

    def test_outage_is_told_after_three_runs(s):
        s.breaks(requests.exceptions.ConnectionError("x"))
        told = []
        for _ in range(3):
            s.b.run()
            told.append(s.kinds())
        s.assertEqual(told, [[], [], ["photo_failed"]])

    def test_waits_longer_each_time(s):
        s.assertEqual(s.wait(), 6 * 3600)
        s.breaks(RuntimeError("boom"))
        waits = []
        for _ in range(7):
            s.b.run()
            waits.append(s.wait() // 60)
        s.assertEqual(waits, [10, 20, 40, 80, 160, 320, 360])
        s.assertEqual(s.wait(300), 300)
        s.assertEqual(s.wait(0), 0)  # by hand only
        s.b.svc.refresh_albums = lambda: None
        s.b.run()
        s.assertEqual(s.wait(), 6 * 3600)

    def test_scheduler_is_due_earlier(s):
        folder = cm.get_account_dir(s.b.id)
        os.makedirs(folder, exist_ok=True)
        for name in (".first_sync_done", ".last_scheduled_run"):
            open(os.path.join(folder, name), "w").close()
        ago = time.time() - 700
        os.utime(os.path.join(folder, ".last_scheduled_run"), (ago, ago))
        s.assertFalse(scheduler._due(s.b.id, 6 * 3600))
        s.breaks(RuntimeError("boom"))
        s.b.run()
        s.assertTrue(scheduler._due(s.b.id, 6 * 3600))
        s.assertFalse(scheduler._due(s.b.id, 0))

    def test_crash_counts(s):
        with mock.patch.object(se, "_run_sync_locked", side_effect=KeyError("x")), \
                mock.patch.object(notifier, "notify") as told:
            with s.assertRaises(KeyError):
                se.run_sync(s.b.id)
        s.assertEqual((told.call_args[0][1], s.wait()), ("photo_failed", 600))

    def test_expired_session_has_its_own_message(s):
        cm.update_account(s.b.id, {"status": "re_auth_needed"})
        s.breaks(RuntimeError("boom"))
        s.b.run()
        s.assertEqual((s.kinds(), s.wait()), ([], 6 * 3600))

    def test_missing_photos_are_told_after_two_runs(s):
        s.b.fail = {"https://x/2"}
        s.b.run()
        s.assertEqual(s.kinds(), [])
        s.b.run()
        s.assertEqual(s.b.notes, [("photo_incomplete", ["a@example.com", 1])])
        s.b.notes = []
        s.b.fail = set()
        s.b.run()
        s.assertEqual((s.kinds(), photo_outcome._load(s.b.id)["incomplete"]), ([], 0))

    def test_stop_says_nothing(s):
        p = se.SyncProgress(s.b.id)
        p.status, p.failed_photos = "stopped", 5
        photo_outcome.record(s.b.id, p)
        s.assertEqual((s.b.notes, s.wait()), ([], 6 * 3600))

    def unread(s, album, box):
        """Three runs with a list that breaks off, then one that works."""
        real, told = album.photos, []

        def broken(limit=100, offset=0, direction="ASCENDING"):
            if offset >= 100:
                raise RuntimeError("Apple's list")
            return real(limit, offset, direction)

        s.b = box
        album.photos = broken
        with mock.patch.object(se.time, "sleep"):
            for _ in range(3):
                s.assertEqual(box.run().status, "complete")
                told.append(s.kinds())
        s.assertEqual((told, s.wait()), ([[], [], ["photo_failed"]], 2400))
        album.photos = real
        box.run()
        s.assertEqual((s.kinds(), s.wait()), ([], 6 * 3600))

    def test_list_breaks_off(s):
        album = Album("All Photos", [photo(i, 100) for i in range(250)])
        s.unread(album, Box(Svc(album)))

    def test_list_breaks_off_on_several_tracks(s):
        album = Album("Trip", [photo(i, 100) for i in range(1100)])
        s.unread(album, Box(Svc(Album("All Photos", []), {"Trip": album}),
                            selected={"All Photos": False, "Trip": True}))

    def test_no_addresses_in_messages(s):
        raw = ("HTTPSConnectionPool(host='setup.icloud.com', port=443): Max retries exceeded with url: "
               "/setup/ws/1/validate?clientId=ABC-1&dsid=12345 (Caused by X)")
        for text in (raw, "403 for https://p1.icloud.com/B/secret?o=key", "clientId=ABC-1 dsid=12345",
                     "The shared albums could not be read: " + raw):
            sent = notifier.error_text(text)
            for part in ("ABC-1", "12345", "secret", "key"):
                s.assertNotIn(part, sent)
        s.breaks(requests.exceptions.ConnectionError(raw))
        s.assertTrue(s.b.run().error.startswith("Could not reach Apple's iCloud servers."))

    def test_texts(s):
        with mock.patch.object(notifier, "_dsm_language", return_value="ger"):
            s.assertIn("voll", notifier.error_text("Disk full — sync aborted"))
            s.assertEqual(notifier.error_text("Trip: the photo list could not be read completely"),
                          "Trip: Die Fotoliste konnte nicht vollständig gelesen werden. "
                          "Die fehlenden Fotos folgen beim nächsten Sync.")
            title, text = notifier.render("photo_failed_title", "photo_failed_msg", ["a@b", "X"])
        s.assertEqual((title, text), ("iCloud Fotos: Sync fehlgeschlagen",
                                      "Der Foto-Sync von a@b ist fehlgeschlagen: X"))
        for lang in ("enu", "ger", "nld", "chs"):
            texts = notifier._load_texts(lang)
            for key in ("photo_failed_title", "photo_failed_msg", "photo_incomplete_title", "photo_incomplete_msg"):
                s.assertIn(key, texts, lang)


if __name__ == "__main__":
    unittest.main()
