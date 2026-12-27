"""A sidecar with our digest but a document type is not ours and never parsed.

The digest is no secret: anyone who may write to the target folder can make
a file pass the check. Parsing an entity bomb would blow up the memory of
the sync, so files with a DOCTYPE or ENTITY are left alone.

Run with: python3.8 -m unittest discover -s tests -v
"""
import os
import sys
import unittest
from unittest import mock

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "spk", "icloudsync", "src")
sys.path[:0] = [os.path.join(SRC, "lib"), os.path.join(SRC, "lib", "vendor")]
sys.dont_write_bytecode = True

import xmp_sidecar as xs  # noqa: E402

BOMB = (b'<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
        b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>\n')


def forged():
    """Our own file with an entity bomb after the XML declaration, and the
    digest made to fit again."""
    ours = xs.render((True, "t", "", ()), {"Albums|A"})
    head, rest = ours.split(b"\n", 1)
    content = head + b"\n" + BOMB + rest.replace(b"Albums|A", b"Albums|&c;")
    digest = xs._digest(content.replace(content[content.index(b'Digest="') + 8:][:64], xs._NO_DIGEST.encode(), 1))
    return content.replace(content[content.index(b'Digest="') + 8:][:64], digest.encode(), 1)


class ForgedSidecarTest(unittest.TestCase):
    def test_own_file_still_ours(self):
        self.assertTrue(xs._is_ours(xs.render((True, "t", "", ()), {"Albums|A"})))

    def test_forged_file_is_not_ours(self):
        content = forged()
        self.assertIn(b"<!ENTITY", content)
        self.assertFalse(xs._is_ours(content))

    def test_forged_file_is_not_parsed(self):
        with mock.patch.object(xs.ElementTree, "fromstring", side_effect=AssertionError("parsed")):
            self.assertFalse(xs._is_ours(forged()))


if __name__ == "__main__":
    unittest.main()
