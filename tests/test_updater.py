import unittest

from norwindoss.updater import is_newer, parse_version


class UpdaterTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(parse_version("0.10.0-beta"), (0, 10, 0))

    def test_is_newer(self):
        self.assertTrue(is_newer("v0.10.0", "0.9.9"))
        self.assertTrue(is_newer("1.0.0", "0.1.0"))
        self.assertFalse(is_newer("v0.1.0", "0.1.0"))
        self.assertFalse(is_newer("0.0.9", "0.1.0"))
