"""
Tests of album names that iCloud allows and the handlers must not change.

Run with: python3.8 -m unittest discover -s tests -v
"""

import unittest
from unittest import mock

import photo_account  # noqa: F401  (puts the package's lib on the path)
from handlers import config as config_handler


class Params(dict):
    def getvalue(self, key, default=None):
        return self.get(key, default)


class AlbumNameTest(unittest.TestCase):
    def test_selection_keeps_surrounding_spaces(self):
        for name in ("Trip ", " Trip", "Trip"):
            with mock.patch.object(config_handler, "_sync_running", return_value=False), \
                    mock.patch.object(config_handler.config_manager, "set_album_sync") as save:
                result = config_handler._set_album(Params(account_id="a", album=name))
            self.assertTrue(result["success"])
            save.assert_called_once_with("a", name, True, library=None)
