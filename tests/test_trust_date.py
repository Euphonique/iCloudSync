"""
Tests of the warning before Apple's trust in this device ends.

Run with: python3.8 -m unittest discover -s tests -v
"""

import http.cookiejar
import os
import sys
import time
import unittest
from unittest import mock

from photo_account import SRC, Album, Box, Svc, cm, icloud_client, notifier

sys.path.insert(0, os.path.join(SRC, "bin"))
import scheduler
from pyicloud_ipd import base as pb

DAY = 86400


class TrustTest(unittest.TestCase):
    def setUp(s):
        s.b = Box(Svc(Album("All Photos", [])))
        s.dir = cm.get_account_dir(s.b.id)
        os.makedirs(s.dir, exist_ok=True)

    def trust(s, api, days):
        api.session.cookies.set_cookie(http.cookiejar.Cookie(
            0, "X-APPLE-WEBAUTH-HSA-TRUST", "t", None, False, ".icloud.com", True, True, "/", True,
            True, int(time.time() + days * DAY), False, None, None, {}))

    def api(s, days):
        api = pb.PyiCloudService("com", "a@example.com", cookie_directory=s.dir, auto_authenticate=False)
        api.data = {"dsInfo": {"hsaVersion": 2, "hasICloudQualifyingDevice": True, "dsid": "1"},
                    "hsaTrustedBrowser": True, "webservices": {"x": 1}}
        api.session_data["session_token"] = "old"
        if days is not None:
            s.trust(api, days)
        return api

    def client(s, api):
        c = icloud_client.ICloudClient(s.b.id, "a@example.com")
        c.api = api
        return c

    def saved(s):
        return cm.get_account(s.b.id).get("trust_expires")

    def test_date_is_noted(s):
        api = s.api(40)
        api.trust_session = mock.Mock()
        s.client(api)._note_trust()
        s.assertAlmostEqual(s.saved(), time.time() + 40 * DAY, delta=60)
        s.trust(api, 5)
        s.client(api)._note_trust()
        s.assertAlmostEqual(s.saved(), time.time() + 5 * DAY, delta=60)
        api.trust_session.assert_not_called()

    def test_warning_uses_the_real_date(s):
        def told(**acc):
            with mock.patch.object(notifier, "notify") as n:
                scheduler._check_auth_notifications(dict({"id": s.b.id, "apple_id": "a", "status": "authenticated"}, **acc))
            return n.call_args and n.call_args[1]["args"][1]
        now = time.time()
        s.assertIsNone(told(authenticated_at=now - 70 * DAY))  # was a false alarm
        s.assertIsNone(told(authenticated_at=now - 70 * DAY, trust_expires=now + 30 * DAY))
        s.assertIsNone(told(trust_expires=now - DAY))
        s.assertEqual(told(trust_expires=now + 5.5 * DAY), 5)

    def test_unknown_date(s):
        s.client(s.api(None))._note_trust()
        s.assertIsNone(s.saved())


if __name__ == "__main__":
    unittest.main()
