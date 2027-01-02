"""
Sign-in with an account whose SRP salt starts with a zero byte (#66).

Apple is played by an SRP-6a server of our own that takes the salt as the
bytes it sent. No network needed.

Run with: python3.8 -m unittest discover -s tests -v
"""
import base64
import hashlib
import json
import os
import sys
import unittest
from unittest import mock

LIB = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "spk", "icloudsync", "src", "lib")
sys.path[:0] = [LIB, os.path.join(LIB, "vendor")]

from pyicloud_ipd import base
from pyicloud_ipd.exceptions import PyiCloudFailedLoginException
from srp import _pysrp

N, G = _pysrp.get_ng(_pysrp.NG_2048, None, None)
USER, PASSWORD = "user@example.com", "correct horse"


def sha(*parts):
    return hashlib.sha256(b"".join(parts)).digest()


def num(data):
    return int.from_bytes(data, "big")


def raw(n):
    return n.to_bytes((n.bit_length() + 7) // 8, "big")


def pad(n):
    return n.to_bytes(256, "big")


class Apple:
    """signin/init and signin/complete; 401 for a wrong proof."""

    def __init__(self, salt, protocol):
        self.salt, self.protocol = salt, protocol
        digest = hashlib.sha256(PASSWORD.encode())
        digest = digest.hexdigest().encode() if protocol == "s2k_fo" else digest.digest()
        key = hashlib.pbkdf2_hmac("sha256", digest, salt, 1000, 32)
        self.verifier = pow(G, num(sha(salt, sha(b":", key))), N)
        self.secret = num(os.urandom(32))
        self.public = (num(sha(pad(N), pad(G))) * self.verifier + pow(G, self.secret, N)) % N

    def post(self, url, data=None, **kwargs):
        sent = json.loads(data)
        if url.endswith("/signin/init"):
            self.client = num(base64.b64decode(sent["a"]))
            return mock.Mock(status_code=200, json=lambda: {
                "salt": base64.b64encode(self.salt).decode(), "b": base64.b64encode(raw(self.public)).decode(),
                "c": "c", "iteration": 1000, "protocol": self.protocol})
        u = num(sha(pad(self.client), pad(self.public)))
        key = sha(raw(pow(self.client * pow(self.verifier, u, N), self.secret, N)))
        group = bytes(a ^ b for a, b in zip(sha(raw(N)), sha(pad(G))))
        m1 = sha(group, sha(USER.encode()), self.salt, raw(self.client), raw(self.public), key)
        m2 = sha(raw(self.client), m1, key)
        right = [base64.b64encode(m).decode() for m in (m1, m2)] == [sent["m1"], sent["m2"]]
        # 409: password accepted, two-factor code needed
        return mock.Mock(status_code=409 if right else 401, text="-20101")


class SaltTest(unittest.TestCase):
    def sign_in(self, salt, protocol, password=PASSWORD):
        service = base.PyiCloudService.__new__(base.PyiCloudService)
        service.apple_id, service.session_data, service.client_id = USER, {}, "auth-1"
        service.AUTH_ENDPOINT, service.HOME_ENDPOINT = base.AUTH_ENDPOINT, base.HOME_ENDPOINT
        service.session = Apple(salt, protocol)
        service._authenticate_srp(password)

    def test_right_password(self):
        for protocol in ("s2k", "s2k_fo"):
            for start in (b"\x07", b"\x00\x07", b"\x00\x00\x07"):
                with self.subTest(protocol=protocol, start=start):
                    self.sign_in((start + os.urandom(16))[:16], protocol)

    def test_wrong_password(self):
        with self.assertRaises(PyiCloudFailedLoginException):
            self.sign_in(b"\x00" + os.urandom(15), "s2k", "wrong")


if __name__ == "__main__":
    unittest.main()
