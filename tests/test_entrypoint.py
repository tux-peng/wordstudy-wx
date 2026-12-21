"""Headless tests for the default and compatibility launchers."""
import sys
import unittest
from types import ModuleType
from unittest.mock import Mock, patch

from wordstudy import __main__, wx_main


class EntrypointTests(unittest.TestCase):
    def test_default_and_legacy_launchers_use_wx(self):
        fake = ModuleType("wordstudy.wx_app")
        fake.main = Mock(return_value=0)
        with patch.dict(sys.modules, {"wordstudy.wx_app": fake}), \
                patch.object(sys, "argv", ["wordstudy"]):
            self.assertEqual(__main__.main(), 0)
            self.assertEqual(wx_main.main(), 0)
        self.assertEqual(fake.main.call_count, 2)

    def test_import_check_does_not_start_gui(self):
        fake = ModuleType("wordstudy.wx_app")
        fake.main = Mock()
        with patch.dict(sys.modules, {"wordstudy.wx_app": fake}), \
                patch.object(sys, "argv", ["wordstudy", "--check-imports"]), \
                patch("wordstudy.module_downloader.create_download_ssl_context") as load_cas:
            self.assertEqual(__main__.main(), 0)
        fake.main.assert_not_called()
        load_cas.assert_called_once_with()

    def test_import_check_fails_when_bundle_cannot_load(self):
        fake = ModuleType("wordstudy.wx_app")
        fake.main = Mock()
        with patch.dict(sys.modules, {"wordstudy.wx_app": fake}), \
                patch.object(sys, "argv", ["wordstudy", "--check-imports"]), \
                patch("wordstudy.module_downloader.create_download_ssl_context",
                      side_effect=OSError("missing CA bundle")):
            with self.assertRaisesRegex(OSError, "missing CA bundle"):
                __main__.main()
        fake.main.assert_not_called()
