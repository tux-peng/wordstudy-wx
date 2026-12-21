"""Offline tests for the MyBible registry parser and shared downloader."""
import io
import json
import ssl
import tempfile
import urllib.error
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile
import certifi

from wordstudy.module_downloader import (
    DownloadError, _read_url, create_download_ssl_context, parse_registry,
)


class DownloadSSLTests(unittest.TestCase):
    def test_certifi_bundle_adds_trusted_roots(self):
        self.assertTrue(Path(certifi.where()).is_file())
        # Start without loading system CAs explicitly; some runtimes preload a root.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        initial_cas = context.cert_store_stats()["x509_ca"]
        with patch("wordstudy.module_downloader.ssl.create_default_context",
                   return_value=context) as default_context:
            actual = create_download_ssl_context()
        default_context.assert_called_once_with()
        self.assertIs(actual, context)
        self.assertGreater(actual.cert_store_stats()["x509_ca"], initial_cas)
        self.assertEqual(actual.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(actual.check_hostname)

    def test_default_context_remains_verified(self):
        context = create_download_ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreater(context.cert_store_stats()["x509_ca"], 0)

    def test_verified_context_passed_for_https_and_http_redirects(self):
        for url in ("https://example.org/module.zip", "http://example.org/module.zip"):
            with self.subTest(url=url), patch(
                "wordstudy.module_downloader.urllib.request.urlopen"
            ) as urlopen:
                response = urlopen.return_value.__enter__.return_value
                response.geturl.return_value = "https://example.org/module.zip"
                response.read.return_value = b"module"
                self.assertEqual(_read_url(url, 100), b"module")
                request = urlopen.call_args.args[0]
                self.assertEqual(request.full_url, url)
                self.assertEqual(urlopen.call_args.kwargs["timeout"], 30)
                context = urlopen.call_args.kwargs["context"]
                self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                self.assertTrue(context.check_hostname)
                self.assertGreater(context.cert_store_stats()["x509_ca"], 0)
                response.read.assert_called_once_with(101)

    def test_missing_bundle_fails_before_network_access(self):
        with tempfile.TemporaryDirectory() as directory, patch(
            "wordstudy.module_downloader.certifi.where",
            return_value=str(Path(directory) / "missing.pem"),
        ), patch("wordstudy.module_downloader.urllib.request.urlopen") as urlopen:
            with self.assertRaises(DownloadError):
                _read_url("https://example.org/module.zip", 100)
            urlopen.assert_not_called()

    def test_verification_failure_is_not_retried_insecurely(self):
        failure = urllib.error.URLError(ssl.SSLCertVerificationError("untrusted"))
        with patch("wordstudy.module_downloader.urllib.request.urlopen",
                   side_effect=failure) as urlopen:
            with self.assertRaisesRegex(DownloadError, "untrusted"):
                _read_url("https://example.org/module.zip", 100)
            urlopen.assert_called_once()


class RegistryTests(unittest.TestCase):
    def sample(self):
        return {
            "hosts": [{"alias": "mirror", "path": "https://example.org/%s"}],
            "downloads": [
                {"abr": "KJV", "fil": "KJV.SQLite3", "lng": "en", "des": "King James Version",
                 "url": ["{mirror}KJV.SQLite3"], "upd": "2026-01-01", "siz": "4 MB"},
                {"abr": "ABC", "fil": "ABC.commentaries", "lng": "en",
                 "url": ["{mirror}ABC.commentaries"]},
                {"abr": "DICT", "fil": "DICT.dictionary", "lng": "en",
                 "url": ["https://example.org/DICT.dictionary"]},
                {"abr": "BAD", "fil": "../BAD.SQLite3", "url": ["{mirror}BAD.SQLite3"]},
                {"abr": "UNSUPPORTED", "fil": "UNSUPPORTED.book.SQLite3", "url": ["{mirror}x"]},
            ],
        }

    def test_json_catalog(self):
        result = parse_registry(json.dumps(self.sample()).encode())
        self.assertEqual({m.abbreviation for m in result}, {"KJV", "ABC", "DICT"})
        self.assertEqual({m.kind for m in result}, {"Bible", "Commentary", "Dictionary"})
        self.assertEqual(next(m for m in result if m.abbreviation == "KJV").urls,
                         ("https://example.org/KJV.SQLite3",))

    def test_sqlite3_suffix_does_not_make_non_bible_module_a_bible(self):
        source = self.sample()
        source["downloads"].extend([
            {"abr": "PLAN", "fil": "PLAN.plan.SQLite3",
             "url": ["{mirror}PLAN.plan.SQLite3"]},
            {"abr": "BOOK", "fil": "BOOK.book.SQLite3",
             "url": ["{mirror}BOOK.book.SQLite3"]},
            {"abr": "DEV", "fil": "DEV.devotions.SQLite3",
             "url": ["{mirror}DEV.devotions.SQLite3"]},
        ])
        names = {item.abbreviation for item in parse_registry(json.dumps(source).encode())}
        self.assertIn("KJV", names)
        self.assertTrue({"PLAN", "BOOK", "DEV", "UNSUPPORTED"}.isdisjoint(names))

    def test_zipped_catalog(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            archive.writestr("registry.json", json.dumps(self.sample()))
        self.assertEqual(len(parse_registry(out.getvalue())), 3)

    def test_registry_hidden_entries_are_excluded_by_default(self):
        source = self.sample()
        source["downloads"].extend([
            {"abr": "ALT", "fil": "ALT", "lng": "en", "url": ["{mirror}ALT"], "hid": True, "lic": "*"},
            {"abr": "NKJV", "fil": "NKJV", "lng": "en", "url": ["{mirror}NKJV"], "hid": True, "lic": "*"},
            {"abr": "AMP", "fil": "AMP", "lng": "en", "url": ["{mirror}AMP"], "hid": True, "lic": "*"},
            {"abr": "LICENSED", "fil": "LICENSED", "lng": "en",
             "url": ["{mirror}LICENSED"], "lic": "Attribution required"},
        ])
        with patch.dict("os.environ", {"WORDSTUDY_SHOW_HIDDEN_MODULES": "0"}):
            result = parse_registry(json.dumps(source).encode())
        names = {item.abbreviation for item in result}
        self.assertTrue({"ALT", "NKJV", "AMP"}.isdisjoint(names))
        self.assertIn("LICENSED", names)

    def test_hidden_override_for_testing(self):
        source = self.sample()
        source["downloads"].append(
            {"abr": "AMP", "fil": "AMP", "lng": "en", "url": ["{mirror}AMP"], "hid": True}
        )
        payload = json.dumps(source).encode()
        with patch.dict("os.environ", {"WORDSTUDY_SHOW_HIDDEN_MODULES": "1"}):
            result = parse_registry(payload)
            self.assertIn("AMP", {module.abbreviation for module in result})
        with patch.dict("os.environ", {"WORDSTUDY_SHOW_HIDDEN_MODULES": "0"}):
            result = parse_registry(payload, include_hidden=True)
            self.assertIn("AMP", {module.abbreviation for module in result})
            result = parse_registry(payload, include_hidden=False)
            self.assertNotIn("AMP", {module.abbreviation for module in result})

    def test_invalid_catalog(self):
        with self.assertRaises(DownloadError):
            parse_registry(b'{"downloads": {}}')

if __name__ == "__main__":
    unittest.main()
