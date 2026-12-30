"""
Tests of folders iCloud Sync may not write to (#34) and of the default shared
folder that is only created when it is used (#41).

Run with: python3.8 -m unittest discover -s tests -v
"""

import os
import tempfile
import types
import unittest
from unittest import mock

import photo_account as base
from photo_account import cm, se
import messages
from handlers import config as config_handler


class Response:
    status_code = 200

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield b"x" * 10


class NoWriteTest(unittest.TestCase):
    def setUp(s):
        s.root = tempfile.mkdtemp(dir=base.TMP)
        s.session = mock.Mock(get=mock.Mock(return_value=Response()))
        se._take_no_write(s.root)

    def test_folder_cannot_be_made(s):
        dest = os.path.join(s.root, "Photostream", "2017", "08", "IMG_1.JPG")
        with mock.patch.object(se, "_makedirs_safe", side_effect=PermissionError(13, "Permission denied")):
            s.assertFalse(base.DOWNLOAD("https://x/1", dest, s.root, session=s.session))
        s.assertEqual(se._take_no_write(s.root), {os.path.dirname(dest)})
        s.assertEqual(se._take_no_write(s.root), set())  # once per run

    def test_file_cannot_be_written_no_retry(s):
        dest = os.path.join(s.root, "Photostream", "IMG_1.JPG")
        real_open = open

        def refuse(path, *a, **k):
            if str(path).endswith(".part"):
                raise PermissionError(13, "Permission denied", path)
            return real_open(path, *a, **k)
        with mock.patch("builtins.open", refuse), mock.patch.object(se.time, "sleep") as sleep:
            s.assertFalse(base.DOWNLOAD("https://x/1", dest, s.root, session=s.session))
        s.assertEqual((s.session.get.call_count, sleep.call_count), (1, 0))
        s.assertEqual(se._take_no_write(s.root), {os.path.dirname(dest)})

    def test_only_folders_of_this_target(s):
        other = tempfile.mkdtemp(dir=base.TMP)
        se._note_no_write(os.path.join(other, "a"))
        s.assertEqual(se._take_no_write(s.root), set())
        s.assertEqual(se._take_no_write(other), {os.path.join(other, "a")})

    def test_warning_has_a_key(s):
        key, args = messages.classify(se.NO_WRITE % (3, "/volume1/iCloudPhotos"))
        s.assertEqual((key, args), ("no_write_subfolders", ["3", "/volume1/iCloudPhotos"]))


class Params(dict):
    def getvalue(self, key, default=None):
        return self.get(key, default)


class DefaultShareTest(unittest.TestCase):
    def check(s, path, exists=False):
        real_isdir, real_lexists = os.path.isdir, os.path.lexists
        with mock.patch.object(cm, "DEFAULT_TARGET_DIR", "/volume9/iCloudPhotos"), \
                mock.patch.object(config_handler, "_resolve_share_path", lambda p: p), \
                mock.patch.object(config_handler, "_resolve_home_path", lambda p, u="": p), \
                mock.patch("os.path.isdir", lambda p: p == "/volume9" or real_isdir(p)), \
                mock.patch("os.path.lexists", lambda p: exists if p.startswith("/volume9") else real_lexists(p)):
            return config_handler._validate_path(Params(path=path))["data"]

    def test_missing_default_share(s):
        data = s.check("/volume9/iCloudPhotos")
        s.assertEqual(data["create_share"], {"name": "iCloudPhotos", "volume": "/volume9"})
        s.assertFalse(data["writable"])

    def test_not_for_other_folders(s):
        for path in ("/volume9/Other", "/volume9/iCloudPhotos/sub"):
            with s.subTest(path=path), mock.patch("users.write_allowed", return_value=False):
                s.assertNotIn("create_share", s.check(path))

    def test_existing_share(s):
        with mock.patch("users.write_allowed", return_value=False):
            s.assertNotIn("create_share", s.check("/volume9/iCloudPhotos", exists=True))


if __name__ == "__main__":
    unittest.main()
