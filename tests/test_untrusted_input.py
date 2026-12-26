"""Tests for addresses, redirects and log texts that come from outside.

Run with: python3.8 -m unittest discover -s tests -v
Needs no DSM, no network and no iCloud account.
"""
import atexit
import http.server
import importlib.machinery
import importlib.util
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "spk", "icloudsync", "src")
sys.path[:0] = [os.path.join(SRC, "lib"), os.path.join(SRC, "lib", "vendor")]
sys.dont_write_bytecode = True

import immich_client
import log_utils
import requests


def load_api():
    """api.cgi as a module: the name has no .py, so import cannot find it.

    Its handlers open their log files on import, so these go to a temporary
    folder and the data of an installed package stays untouched.
    """
    logs = tempfile.mkdtemp(prefix="icloudsync-test-")
    atexit.register(shutil.rmtree, logs, ignore_errors=True)
    log_utils.LOG_DIR = logs
    loader = importlib.machinery.SourceFileLoader("api_cgi", os.path.join(SRC, "app", "api.cgi"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("api_cgi", loader))
    loader.exec_module(module)
    return module


api = load_api()

GOOD = [
    "https://cvws.icloud-content.com/B/a%20b?o=1&e=2&f=x@y",
    "https://cvws.icloud-content.com.cn:443/a",
    "https://CVWS.iCloud-Content.com/a",
]
BAD = [
    "https://nas:9443\\@x.icloud-content.com/",
    "https://nas\\.icloud-content.com/",
    "https://nas@x.icloud-content.com/",
    "https://x.icloud-content.com:8443/",
    "https://x.icloud-content.com:x/",
    "http://x.icloud-content.com/",
    "https://nas/@x.icloud-content.com",
    "https://nas#.icloud-content.com",
    "https://nas\t.icloud-content.com/",
    "https://icloud-content.com.evil.example/",
    "",
]


class HostCheckTest(unittest.TestCase):
    def test_apple_addresses(self):
        for url in GOOD:
            with self.subTest(url=url):
                self.assertTrue(api._is_icloud_url(url))

    def test_other_addresses(self):
        for url in BAD:
            with self.subTest(url=url):
                self.assertFalse(api._is_icloud_url(url))

    def test_no_request_to_other_servers(self):
        """thumb, download and download_zip refuse before anything is sent."""
        url = BAD[0]
        body = json.dumps({"items": [{"url": url, "filename": "a.jpg"}]})
        for name, call in (("thumb", api.proxy_thumb), ("download", api.download_photo),
                           ("download_zip", lambda: api.download_zip(body))):
            with self.subTest(method=name), \
                    mock.patch.object(api.cgi, "FieldStorage") as form, \
                    mock.patch.object(requests, "get") as get, \
                    mock.patch("sys.stdout", io.StringIO()) as out:
                form.return_value.getvalue.side_effect = (
                    lambda key, default="": url if key == "url" else default)
                call()
                get.assert_not_called()
                self.assertIn("400 Bad Request", out.getvalue())


class ImmichRedirectTest(unittest.TestCase):
    def test_key_stays_with_its_server(self):
        seen = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen[self.server.name + self.path] = self.headers.get("x-api-key")
                target = {"/api/away": other, "/api/here": own}.get(self.path)
                if target:
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:%d/end" % target.server_port)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        own, other = (http.server.HTTPServer(("127.0.0.1", 0), Handler) for _ in range(2))
        own.name, other.name = "own", "other"
        for server in (own, other):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        client = immich_client.ImmichClient("http://127.0.0.1:%d" % own.server_port, "key")
        self.addCleanup(client.session.close)
        client._request("GET", "/away")
        client._request("GET", "/here")
        self.assertEqual(seen["own/api/away"], "key")
        self.assertIsNone(seen["other/end"])
        self.assertEqual(seen["own/end"], "key")


class LogEntryTest(unittest.TestCase):
    def test_no_forged_entries(self):
        formatter = log_utils.RedactingFormatter()
        for br in ("\n", "\r", "\r\n", "\u2028", "\x85", "\x0b"):
            with self.subTest(line_break=br):
                record = logging.LogRecord(
                    "drive", logging.ERROR, "", 0,
                    "Failed: a%s2026-01-01 00:00:00 [ERROR] x@other: forged", (br,), None)
                record.acct = "@mine"
                text = formatter.format(record) + "\n"
                self.assertEqual(log_utils.filter_text(text, {"other"}, False), "")
                self.assertEqual(len(list(log_utils.split_entries(text.splitlines(True)))), 1)


if __name__ == "__main__":
    unittest.main()
