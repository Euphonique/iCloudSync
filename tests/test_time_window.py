"""
Tests of the time window for scheduled photo syncs.
Run with: python3.8 -m unittest discover -s tests -v
"""

import datetime, os, sys, time, unittest
from unittest import mock

from photo_account import Album, Box, Svc, cm, photo, se
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(cm.__file__)), "bin"))
import scheduler, time_window as tw

HOUR = 3600
NIGHT = {"time_window": {"enabled": True, "from": 22, "to": 6}}
DAY = {"time_window": {"enabled": True, "from": 9, "to": 17}}


def at(day, hour, minute=0, month=6):
    return datetime.datetime(2026, month, day, hour, minute).timestamp()


class WindowTest(unittest.TestCase):
    def test_open(s):
        for config, hours in ((NIGHT, [22, 23, 0, 1, 2, 3, 4, 5]), (DAY, list(range(9, 17)))):
            s.assertEqual([h for h in range(24) if tw.is_open(config, at(3, h, 59))], sorted(hours))

    def test_no_window(s):
        for window in (None, {}, "x", {"enabled": False}, {"enabled": True, "from": 5, "to": 5},
                       {"enabled": True, "from": "x"}, {"enabled": True, "from": 25, "to": 3}):
            config = {"time_window": window}
            s.assertTrue(tw.is_open(config, at(3, 12)))
            s.assertFalse(tw.limits(config))
            s.assertEqual(tw.next_run(config, 1000, 50, at(3, 12)), 1050)

    def test_limits(s):
        s.assertTrue(tw.limits(NIGHT) and tw.limits(DAY))

    def test_first_run_when_it_opens(s):
        """Also if the interval is not over, see the module."""
        last = at(3, 5, 30)
        s.assertEqual(tw.next_run(NIGHT, last, 24 * HOUR, at(3, 12)), at(3, 22))
        s.assertEqual(tw.next_run(NIGHT, last, 24 * HOUR, at(3, 23)), at(3, 22))
        s.assertEqual(tw.next_run(NIGHT, last, 24 * HOUR, at(4, 2)), at(3, 22))

    def test_interval_in_the_window(s):
        s.assertEqual(tw.next_run(NIGHT, at(3, 22, 20), HOUR, at(3, 23)), at(3, 23, 20))
        s.assertEqual(tw.next_run(NIGHT, at(3, 23, 30), HOUR, at(3, 23, 40)), at(4, 0, 30))
        s.assertEqual(tw.next_run(NIGHT, at(4, 1), HOUR, at(4, 3)), at(4, 2))
        s.assertEqual(tw.next_run(NIGHT, at(4, 5, 30), HOUR, at(4, 5, 40)), at(4, 22))
        s.assertEqual(tw.next_run(NIGHT, at(3, 23), 24 * HOUR, at(4, 1)), at(4, 22))
        s.assertEqual(tw.next_run(DAY, at(3, 10), HOUR, at(3, 18)), at(4, 9))

    def test_clock_change(s):
        old = os.environ.get("TZ")
        os.environ["TZ"] = "Europe/Berlin"
        time.tzset()
        try:
            for month, day in ((3, 29), (10, 25)):  # 2026
                opens = tw.next_run(NIGHT, at(day, 5, 0, month), HOUR, at(day, 12, 0, month))
                s.assertEqual(datetime.datetime.fromtimestamp(opens).hour, 22)
                opens = tw.next_run(DAY, at(day - 1, 12, 0, month), HOUR, at(day - 1, 20, 0, month))
                s.assertEqual(datetime.datetime.fromtimestamp(opens), datetime.datetime(2026, month, day, 9))
        finally:
            os.environ.pop("TZ") if old is None else os.environ.update(TZ=old)
            time.tzset()


class SchedulerTest(unittest.TestCase):
    def setUp(s):
        s.b = Box(Svc(Album("All Photos", [photo(i) for i in range(20)])), parallel_downloads=1, sync_interval_hours=6)
        s.b.cfg.update(NIGHT)
        s.now = at(3, 12)
        folder = cm.get_account_dir(s.b.id)
        os.makedirs(folder, exist_ok=True)
        open(os.path.join(folder, ".first_sync_done"), "w").close()
        s.last = os.path.join(folder, ".last_scheduled_run")
        s.ended(at(2, 23))
        for p in (mock.patch.object(scheduler, "time", mock.Mock(time=lambda: s.now)),
                  mock.patch.object(cm, "get_sync_config", lambda a: s.b.cfg)):
            p.start()
            s.addCleanup(p.stop)

    def ended(s, when):
        open(s.last, "w").close()
        os.utime(s.last, (when, when))

    def due(s, when, interval=6 * HOUR):
        s.now = when
        return scheduler._due(s.b.id, interval)

    def test_due(s):
        s.assertEqual([h for h in range(24) if s.due(at(3, h))], [5, 22, 23])
        s.assertFalse(s.due(at(3, 23), 0))  # by hand only
        os.remove(s.last)
        s.assertEqual([s.due(at(3, h)) for h in (12, 23)], [False, True])

    def test_stops_at_the_end_and_goes_on(s):
        s.now = at(4, 5, 59)

        def loading(url):
            if s.b.get == 4:
                s.now = at(4, 6)
            scheduler._stop_after_window(s.b.id)
        s.b.onfile = loading
        p = s.b.run()
        s.assertEqual((p.status, s.b.notes), ("stopped", []))
        s.assertLess(s.b.get, 20)
        loaded = s.b.get
        s.ended(at(4, 6))
        s.assertFalse(s.due(at(4, 12)))
        s.assertTrue(s.due(at(4, 22)))
        s.b.onfile = None
        s.assertEqual(s.b.run().status, "complete")
        s.assertEqual(s.b.get, 20 - loaded)

    def test_late_stop_does_not_hit_the_next_run(s):
        se.stop_scheduled(s.b.id)
        s.assertEqual(s.b.run().status, "complete")

    def test_by_hand_at_any_time(s):
        """The scheduler only stops what it started itself."""
        with mock.patch.object(cm, "get_accounts", lambda: [{"id": s.b.id, "status": "authenticated"}]), \
                mock.patch.object(scheduler, "_maybe_drive"), mock.patch.object(scheduler, "_maybe_trim_logs"), \
                mock.patch.object(se, "stop_scheduled") as stop:
            scheduler._tick()
            s.assertFalse(stop.called)
            with mock.patch.dict(scheduler._running, {s.b.id: None}):
                s.now = at(3, 23)
                scheduler._tick()
                s.assertFalse(stop.called)
                s.now = at(4, 6)
                scheduler._tick()
            s.assertEqual(stop.call_args[0], (s.b.id,))


if __name__ == "__main__":
    unittest.main()
