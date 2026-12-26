"""
Tests of the Immich upload progress on the status page.

Uses the made-up iCloud account of photo_account and a made-up Immich.
Run with: python3.8 -m unittest discover -s tests -v
"""

import unittest
from unittest import mock

from photo_account import MB, Album, Box, Svc, cm, lib, se


def rows(*sizes):
    return [{"size": n} for n in sizes]


class MeterTest(unittest.TestCase):
    def setUp(s):
        s.now = 1000.0
        p = mock.patch.object(se.time, "monotonic", lambda: s.now)
        p.start()
        s.addCleanup(p.stop)

    def run_for(s, m, seconds, size, every=1):
        for _ in range(0, seconds, every):
            s.now += every
            m.add({"size": size})

    def test_estimate(s):
        m = se._UploadMeter("A", rows(*[10] * 1000))
        s.run_for(m, 29, 10)
        s.assertIsNone(m.seconds_left())
        s.run_for(m, 71, 10)
        s.assertEqual(m.seconds_left(), 900)
        s.assertEqual(m.to_dict(), {"album": "A", "done": 100, "total": 1000, "bytes_done": 1000,
                                    "bytes_total": 10000, "seconds_left": 900})

    def test_files_already_there_are_forgotten(s):
        """5000 files Immich has already take no time, the rest is slow."""
        m = se._UploadMeter("A", rows(*[10] * 10000))
        for _ in range(5000):
            m.add({"size": 10})
        s.now += 1
        m.add({"size": 10})
        s.run_for(m, 400, 10)
        s.assertAlmostEqual(m.seconds_left(), 4599, delta=20)

    def test_one_big_video(s):
        """Longer than the window: the speed still counts."""
        m = se._UploadMeter("V", rows(1000, 1000, 1000))
        s.now += 1000
        m.add({"size": 1000})
        s.assertEqual(m.seconds_left(), 2000)
        s.now += 1000
        m.add({"size": 1000})
        s.assertEqual(m.seconds_left(), 1000)

    def test_no_sizes_and_end(s):
        m = se._UploadMeter("A", rows(None, 0, 5))
        s.now += 60
        for r in rows(None, 0):
            m.add(r)
        s.assertIsNone(m.seconds_left())
        m.add({"size": 5})
        s.assertEqual((m.seconds_left(), m.done), (0, 3))


class UploadTest(unittest.TestCase):
    def upload(s, stop_at=None, error_at=None):
        """Sync 5 photos into the made-up Immich; the progress file at each upload."""
        b = Box(Svc(Album("All Photos", lib(5, size=2 * MB))))
        seen = []
        import immich_client
        from handlers import status

        class Client:
            def __init__(c, *a): pass
            def bulk_upload_check(c, items):
                return {items[0][0]: ("reject", "there", "duplicate")}
            def upload(c, path, *a, **k):
                p = se.SyncProgress.load(b.id)
                seen.append((p.immich, status._photos_state(b.id)))
                if len(seen) == error_at:
                    raise immich_client.ImmichError("auth", "no")
                if len(seen) == stop_at:
                    se.request_stop(b.id)
                return "id%d" % len(seen), "created"
            def __getattr__(c, name):
                return lambda *a, **k: None
        settings = dict(cm.get_immich_settings(b.id), mode="upload", url="http://x", keep_local_copy=True,
                        sync_albums=False, sync_favorites=False, sync_location=False, api_key_enc="x")
        with mock.patch.object(cm, "get_immich_settings", lambda a: settings), \
                mock.patch.object(cm, "decrypt_secret", lambda *a: "key"), \
                mock.patch.object(immich_client, "ImmichClient", Client), \
                mock.patch.object(se.SyncProgress, "save_throttled", se.SyncProgress.save):
            p = b.run()
        return p, seen, se.SyncProgress.load(b.id)

    def test_progress_during_the_upload(s):
        p, seen, after = s.upload()
        s.assertEqual([u["done"] for u, _ in seen], [1, 2, 3, 4])
        first, state = seen[0]
        s.assertEqual((first["album"], first["total"], first["bytes_done"], first["bytes_total"], first["seconds_left"]),
                      ("All Photos", 5, 2 * MB, 10 * MB, None))
        s.assertEqual((state["state"], state["pct"]), ("syncing", 20))
        s.assertEqual((p.status, after.immich, "immich" in after.to_dict()), ("complete", None, False))

    def test_gone_after_an_error_or_stop(s):
        for how in ({"error_at": 2}, {"stop_at": 2}):
            p, seen, after = s.upload(**how)
            s.assertEqual(len(seen), 2)
            s.assertIsNone(after.immich)
            s.assertEqual(p.status, "stopped" if "stop_at" in how else "complete")


if __name__ == "__main__":
    unittest.main()
