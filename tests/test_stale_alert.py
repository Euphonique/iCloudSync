"""
Tests of the alert for a photo sync that has not succeeded for too long.

Run with: python3 -m unittest discover -s tests -v
"""

import os
import sys
import time
import unittest
from unittest import mock

from photo_account import SRC, Album, Box, Svc, cm, notifier, photo

sys.path.insert(0, os.path.join(SRC, "bin"))
import drive_engine
import overdue

DAY = 24 * 3600


class StaleTest(unittest.TestCase):
    def setUp(s):
        s.b = Box(Svc(Album("All Photos", [photo(1, 100)])))
        os.makedirs(cm.get_account_dir(s.b.id), exist_ok=True)
        s.file = os.path.join(cm.get_account_dir(s.b.id), ".last_photo_success")
        s.channel(True)

    def channel(s, on):
        patch = mock.patch.object(notifier, "has_external", return_value=on)
        patch.start()
        s.addCleanup(patch.stop)

    def aged(s, hours):
        open(s.file, "w").close()
        then = time.time() - hours * 3600 - 60
        os.utime(s.file, (then, then))

    def check(s, interval=DAY):
        with mock.patch.object(notifier, "notify") as told:
            overdue.check(s.b.id, "photo", interval)
        return [c.args[1] for c in told.call_args_list]

    def test_counts_from_now_when_nothing_is_known(s):
        s.assertEqual(s.check(), [])
        s.assertTrue(os.path.exists(s.file))

    def test_alerts_after_the_limit(s):
        s.aged(47)
        s.assertEqual(s.check(), [])
        s.aged(49)
        s.assertEqual(s.check(), ["photo_stale"])

    def test_long_interval_gets_grace(s):
        s.aged(49)
        s.assertEqual(s.check(interval=2 * DAY), [])

    def test_by_hand_only_is_skipped(s):
        s.aged(500)
        s.assertEqual(s.check(interval=0), [])
        s.assertFalse(os.path.exists(s.file))

    def test_needs_email_or_webhook(s):
        s.channel(False)
        s.aged(500)
        s.assertEqual(s.check(), [])
        s.assertFalse(os.path.exists(s.file))

    def test_successful_run_resets(s):
        s.aged(500)
        s.assertEqual(s.b.run().status, "complete")
        s.assertEqual(s.check(), [])

    def test_defaults(s):
        s.assertEqual(notifier.stale_hours("nobody"), 48)
        s.assertEqual(notifier.stale_hours("nobody", "drive"), 24)

    def test_drive_alerts_on_its_own(s):
        s.file = os.path.join(cm.get_account_dir(s.b.id), ".last_drive_success")
        s.aged(23)
        with mock.patch.object(notifier, "notify") as told:
            overdue.check(s.b.id, "drive", 300)
        s.assertFalse(told.called)
        s.aged(25)
        with mock.patch.object(notifier, "notify") as told:
            overdue.check(s.b.id, "drive", 300)
        s.assertEqual(told.call_args.args[1:4],
                      ("drive_stale", "drive_stale_title", "drive_stale_msg"))

    def poll(s, changed, last_status="complete"):
        settings = {"mode": "one_way"}
        manifest = mock.Mock()
        manifest.get.side_effect = lambda k, d=None: {
            "sync_token": "t", "last_full": str(time.time())}.get(k, d)
        with mock.patch.object(cm, "get_drive_settings", return_value=settings), \
                mock.patch.object(drive_engine, "DriveManifest", return_value=manifest), \
                mock.patch.object(drive_engine.icloud_client, "get_client"), \
                mock.patch.object(drive_engine, "DriveClient") as client, \
                mock.patch.object(drive_engine.DriveProgress, "load",
                                  return_value=mock.Mock(status=last_status)), \
                mock.patch.object(overdue, "succeeded") as ok:
            client.return_value.has_changes.return_value = changed
            drive_engine.poll(s.b.id)
        return ok.called

    def test_quiet_drive_counts_as_success(s):
        s.assertTrue(s.poll(False))
        s.assertFalse(s.poll(True))
        s.assertFalse(s.poll(False, "error"))


if __name__ == "__main__":
    unittest.main()
