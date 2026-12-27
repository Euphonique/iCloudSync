"""The signed-in session only goes to Apple: a classic Shared Album is read
only from an https address below icloud.com.

Run with: python3.8 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "spk", "icloudsync", "src")
sys.path[:0] = [os.path.join(SRC, "lib"), os.path.join(SRC, "lib", "vendor")]
sys.dont_write_bytecode = True

from pyicloud_ipd.exceptions import PyiCloudAPIResponseException  # noqa: E402
from pyicloud_ipd.services.shared_streams import _apple_url  # noqa: E402


class AlbumAddressTest(unittest.TestCase):
    def test_apple_address(self):
        url = "https://p23-sharedstreams.icloud.com/123/sharedstreams/"
        self.assertEqual(_apple_url(url), url)

    def test_other_addresses(self):
        for url in ("http://p23-sharedstreams.icloud.com/x", "https://evil.example/x",
                    "https://icloud.com.evil.example/x", "https://x.icloud.com@evil.example/",
                    "", None):
            with self.subTest(url=url):
                with self.assertRaises(PyiCloudAPIResponseException):
                    _apple_url(url)


if __name__ == "__main__":
    unittest.main()
