"""Cross-platform tests for DMG license resource creation and verification."""

import importlib.util
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "dmg_license", ROOT / "packaging" / "dmg_license.py"
)
dmg_license = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dmg_license)


class DmgLicenseTests(unittest.TestCase):
    def test_project_license_is_embedded_without_changes(self):
        path = ROOT / "LICENSE"
        resources = dmg_license.license_resources(path)
        self.assertEqual(resources["TEXT"][0]["Data"], path.read_bytes())
        self.assertEqual(resources["TEXT"][0]["ID"], "5000")
        self.assertIn("LPic", resources)
        self.assertIn("STR#", resources)
        self.assertEqual(plistlib.loads(plistlib.dumps(resources)), resources)

    def test_rtf_and_short_plain_text(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "license.rtf"
            contents = b"{\\rtf1\\ansi License}"
            path.write_bytes(contents)
            resources = dmg_license.license_resources(path)
            self.assertEqual(resources["RTF "][0]["Data"], contents)
            self.assertNotIn("styl", resources)
            path = path.with_suffix(".txt")
            path.write_bytes(b"License\n")
            resources = dmg_license.license_resources(path)
            self.assertEqual(resources["TEXT"][0]["Data"], b"License\n")
            self.assertNotIn("styl", resources)
            path.write_bytes(b"")
            with self.assertRaises(ValueError):
                dmg_license.license_resources(path)
            path.write_bytes("Licensé".encode("utf-8"))
            with self.assertRaises(UnicodeDecodeError):
                dmg_license.license_resources(path)

    def test_attach_writes_and_verifies_resources(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "sample image.dmg"
            image.touch()
            expected = dmg_license.license_resources(ROOT / "LICENSE")

            def write_resources(args, *, check):
                self.assertTrue(check)
                self.assertEqual(args[:4], ["hdiutil", "udifrez", str(image), "-xml"])
                with Path(args[4]).open("rb") as stream:
                    self.assertEqual(plistlib.load(stream), expected)

            with patch.object(dmg_license.subprocess, "run", side_effect=write_resources), \
                    patch.object(dmg_license.subprocess, "check_output",
                                 return_value=plistlib.dumps({"resource-fork": expected})) as read:
                dmg_license.attach_license(image, ROOT / "LICENSE")
                read.assert_called_once_with(["hdiutil", "udifderez", "-xml", str(image)])

    def test_attachment_failure_does_not_verify(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "sample.dmg"
            image.touch()
            with patch.object(dmg_license.subprocess, "run",
                              side_effect=subprocess.CalledProcessError(1, "hdiutil")), \
                    patch.object(dmg_license.subprocess, "check_output") as read:
                with self.assertRaises(subprocess.CalledProcessError):
                    dmg_license.attach_license(image, ROOT / "LICENSE")
                read.assert_not_called()

    def test_missing_resource_fails_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "sample.dmg"
            image.touch()
            resources = dmg_license.license_resources(ROOT / "LICENSE")
            resources["TEXT"][0]["Data"] = b"wrong license"
            with patch.object(dmg_license.subprocess, "run"), \
                    patch.object(dmg_license.subprocess, "check_output",
                                 return_value=plistlib.dumps(resources)):
                with self.assertRaisesRegex(RuntimeError, "TEXT 5000"):
                    dmg_license.attach_license(image, ROOT / "LICENSE")


if __name__ == "__main__":
    unittest.main()
