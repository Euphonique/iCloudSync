"""
Tests of files that share their space on the drive.

RealTest asks the kernel. It needs a folder on Btrfs: the one in ICS_BTRFS, or
the folder of this repository; otherwise it is skipped.
Run with: python3.8 -m unittest discover -s tests -v
"""

import errno, fcntl, os, shutil, tempfile, unittest
from unittest import mock

import photo_account as base
from photo_account import Album, Box, Svc, cm, photo, se
import space_saver as sp, sync_manifest as sm

HERE = os.environ.get("ICS_BTRFS") or os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BTRFS = sp.supported(HERE) and os.access(HERE, os.W_OK)


class Case(unittest.TestCase):
    def setUp(s):
        s.tmp = tempfile.mkdtemp(dir=s.where())
        s.addCleanup(shutil.rmtree, s.tmp)
        s.roots = {}
        for p in (mock.patch.object(sp, "supported", lambda path: True),
                  mock.patch.object(cm, "get_accounts", lambda: [{"id": a} for a in s.roots]),
                  mock.patch.object(cm, "get_sync_config", lambda a: {"target_dir": s.roots[a]})):
            p.start()
            s.addCleanup(p.stop)

    def account(s):
        Box.n += 1
        a = "acc%05d" % Box.n
        s.roots[a] = os.path.join(s.tmp, a)
        os.mkdir(s.roots[a])
        return a

    def write(s, path, data):
        with open(path, "wb") as f:
            f.write(data)
            os.fsync(f.fileno())
        return path

    def save(s, a, name, data, checksum="c", record=None):
        path = s.write(os.path.join(s.roots[a], name), data)
        record = record or name
        sm.mark_synced(a, record, "All Photos", name, path, checksum, len(data))
        return path

    def run_for(s, a, stopped=lambda: False):
        sp.after_sync(a, s.roots[a], stopped)


class LogicTest(Case):
    """The kernel is replaced: what is compared with what, and how often."""
    where = staticmethod(lambda: base.TMP)

    def setUp(s):
        super().setUp()
        s.calls, s.result = [], "shared"

        def share(source, target, size, check):
            check()
            s.calls.append(tuple(os.path.relpath(os.readlink("/proc/self/fd/%d" % f), s.tmp)
                                 for f in (source, target)))
            if isinstance(s.result, Exception):
                raise s.result
            return s.result
        p = mock.patch.object(sp, "_share", share)
        p.start()
        s.addCleanup(p.stop)
        s.data = os.urandom(5000)

    def take(s):
        calls, s.calls = s.calls, []
        return calls

    def test_other_account_once(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data)
        path = s.save(b, "2", s.data)
        s.save(b, "3", s.data, checksum="other")
        s.run_for(b)
        s.assertEqual(s.take(), [(a + "/1", b + "/2")])
        s.run_for(b)
        s.assertEqual(s.take(), [])
        os.remove(path)
        s.write(path + "n", s.data)
        os.rename(path + "n", path)
        os.utime(path, (1, 1))
        s.run_for(b)
        s.assertEqual(len(s.take()), 1)

    def test_same_account_and_hard_links(s):
        a = s.account()
        one = s.save(a, "1", s.data)
        os.link(one, os.path.join(s.roots[a], "2"))
        sm.mark_synced(a, "r", "Album", "2", os.path.join(s.roots[a], "2"), "c", 5000)
        s.run_for(a)
        s.assertEqual(s.take(), [])
        s.save(a, "3", s.data)
        s.run_for(a)
        s.assertEqual(s.take(), [(a + "/1", a + "/3")])

    def test_size_and_small(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data + b"x")
        s.save(b, "1", s.data)
        s.save(a, "2", b"small", checksum="s")
        s.save(b, "2", b"small", checksum="s")
        s.run_for(b)
        s.assertEqual(s.take(), [])

    def test_links_are_not_followed(s):
        a, b = s.account(), s.account()
        secret = s.write(os.path.join(s.tmp, "secret"), s.data)
        path = s.save(a, "1", s.data)
        s.save(b, "1", s.data)
        os.remove(path)
        os.symlink(secret, path)
        s.run_for(b)
        s.run_for(a)
        s.assertEqual(s.take(), [])

    def test_error_not_remembered(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data)
        s.save(b, "1", s.data)
        # EPERM: also tried with the file open for writing, then remembered
        for error, again in ((errno.EIO, 1), (errno.EPERM, 2), (errno.EPERM, 0)):
            s.result = OSError(error, "")
            s.run_for(b)
            s.assertEqual(len(s.take()), again)

    def test_old_kernel(s):
        """Kernel 4.4 wants the target open for writing."""
        a, b = s.account(), s.account()
        for n in "12":
            s.save(a, n, s.data, checksum=n)
            s.save(b, n, s.data, checksum=n)
        modes = []

        def share(source, target, size, check):
            modes.append(fcntl.fcntl(target, fcntl.F_GETFL) & os.O_ACCMODE)
            if modes[-1] != os.O_RDWR:
                raise OSError(errno.EINVAL, "")
            return "shared"
        with mock.patch.object(sp, "_share", share):
            s.run_for(b)
        s.assertEqual(modes, [os.O_RDONLY, os.O_RDWR, os.O_RDWR])

    def test_unsupported(s):
        a, b = s.account(), s.account()
        for n in "123":
            s.save(a, n, s.data, checksum=n)
            s.save(b, n, s.data, checksum=n)
        s.result = OSError(errno.EXDEV, "")
        s.run_for(b)
        s.assertEqual(len(s.take()), 1)
        s.result = "shared"
        s.run_for(b)
        s.assertEqual(len(s.take()), 3)

    def test_stop_goes_on(s):
        a, b = s.account(), s.account()
        for n in "123":
            s.save(a, n, s.data, checksum=n)
            s.save(b, n, s.data, checksum=n)
        s.run_for(b, stopped=lambda: len(s.calls) >= 2)
        s.assertEqual(len(s.take()), 2)
        s.run_for(b)
        s.assertEqual(len(s.take()), 1)

    def test_time_limit(s):
        a, b = s.account(), s.account()
        s.save(a, "1", s.data)
        s.save(b, "1", s.data)
        with mock.patch.object(sp, "MAX_SECONDS", -1):
            s.run_for(b)
        s.assertEqual(s.take(), [])


class SyncTest(unittest.TestCase):
    def test_option(s):
        calls = []
        with mock.patch.object(sp, "after_sync", lambda *a: calls.append(a[:2])):
            b = Box(Svc(Album("All Photos", [photo(1)])))
            b.run()
            s.assertEqual(calls, [])
            b.cfg["save_space"] = True
            b.run()
            s.assertEqual(calls, [(b.id, b.dir)])
        with mock.patch.object(sp, "after_sync", side_effect=RuntimeError):
            s.assertEqual(b.run().status, "complete")

    def test_file_system(s):
        with mock.patch.object(se, "_get_mount_info", lambda p: ("/", "ext4", "")):
            s.assertFalse(sp.supported("/volume1/x"))
        with mock.patch.object(se, "_get_mount_info", lambda p: ("/", "btrfs", "")):
            s.assertTrue(sp.supported("/volume1/x"))
            s.assertFalse(sp.supported(""))


@unittest.skipUnless(BTRFS, "needs a folder on Btrfs")
class RealTest(Case):
    where = staticmethod(lambda: HERE)

    def extents(s, path):
        with open(path, "rb") as f:
            return sp._extents(f.fileno())

    def test_share(s):
        a, b = s.account(), s.account()
        data = os.urandom((20 << 20) + 77)  # more than one chunk
        one, two = s.save(a, "1", data), s.save(b, "1", data)
        os.chmod(one, 0o444)
        os.utime(two, (1000, 1000))
        before = os.stat(two)
        s.assertNotEqual(s.extents(one), s.extents(two))
        s.run_for(b)
        os.sync()
        s.assertEqual(s.extents(one), s.extents(two))
        after = os.stat(two)
        s.assertEqual((before.st_ino, before.st_mtime_ns, before.st_ctime_ns, before.st_mode),
                      (after.st_ino, after.st_mtime_ns, after.st_ctime_ns, after.st_mode))
        with open(two, "rb") as f:
            s.assertEqual(f.read(), data)
        with open(one, "rb") as x, open(two, "rb") as y:
            s.assertEqual(sp._share(x.fileno(), y.fileno(), len(data), lambda: None), "already")
        with open(two, "r+b") as f:
            f.write(b"changed")
        with open(one, "rb") as f:
            s.assertEqual(f.read(), data)

    def test_different(s):
        a, b = s.account(), s.account()
        data = os.urandom(300000)
        one, two = s.save(a, "1", data), s.save(b, "1", data[:-1] + bytes([data[-1] ^ 1]))
        s.run_for(b)
        with open(one, "rb") as x, open(two, "rb") as y:
            s.assertEqual(sp._share(x.fileno(), y.fileno(), len(data), lambda: None), "different")
            s.assertNotEqual(x.read(), y.read())



if __name__ == "__main__":
    unittest.main()
