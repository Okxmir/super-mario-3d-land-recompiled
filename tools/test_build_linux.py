import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

import build_linux
import hd_pack
import render_shared_font


class DownloadTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.payload = b"verified dependency"
        self.expected = hashlib.sha256(self.payload).hexdigest()
        self.cache = self.root / "tool.tar.xz"
        self.url = "https://example.invalid/tool.tar.xz"
        upstream = patch.object(build_linux, "UPSTREAM", self.root)
        upstream.start()
        self.addCleanup(upstream.stop)

    def test_repairs_a_corrupted_cached_archive(self):
        self.cache.write_bytes(b"corrupt previous download")
        with patch.object(build_linux.urllib.request, "urlopen", return_value=io.BytesIO(self.payload)) as request:
            self.assertEqual(build_linux.download(self.cache.name, self.url, self.expected), self.cache)
        request.assert_called_once_with(self.url, timeout=90)
        self.assertEqual(self.cache.read_bytes(), self.payload)

    def test_never_installs_a_mismatched_download(self):
        self.cache.write_bytes(b"corrupt previous download")
        with patch.object(build_linux.urllib.request, "urlopen", return_value=io.BytesIO(b"unexpected bytes")):
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                build_linux.download(self.cache.name, self.url, self.expected)
        self.assertEqual(self.cache.read_bytes(), b"corrupt previous download")
        self.assertEqual(list(self.root.iterdir()), [self.cache])

    def test_reuses_an_already_verified_archive_without_network(self):
        self.cache.write_bytes(self.payload)
        with patch.object(build_linux.urllib.request, "urlopen") as request:
            self.assertEqual(build_linux.download(self.cache.name, self.url, self.expected), self.cache)
        request.assert_not_called()

    def test_retries_a_transient_download_error_then_verifies_the_result(self):
        failure = HTTPError(self.url, 503, "Service unavailable", {}, None)
        with patch.object(build_linux.time, "sleep") as wait, patch.object(
            build_linux.urllib.request, "urlopen", side_effect=[failure, io.BytesIO(self.payload)]
        ) as request:
            self.assertEqual(build_linux.download(self.cache.name, self.url, self.expected), self.cache)
        self.assertEqual(request.call_count, 2)
        wait.assert_called_once_with(1)
        self.assertEqual(self.cache.read_bytes(), self.payload)

    def test_does_not_retry_a_missing_archive(self):
        failure = HTTPError(self.url, 404, "Not found", {}, None)
        with patch.object(build_linux.time, "sleep") as wait, patch.object(
            build_linux.urllib.request, "urlopen", side_effect=failure
        ) as request:
            with self.assertRaises(HTTPError):
                build_linux.download(self.cache.name, self.url, self.expected)
        request.assert_called_once()
        wait.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_dependency_and_hd_hashes_work_without_python_311_helper(self):
        data = b"abc" * (1024 * 512) + b"tail"
        self.cache.write_bytes(data)
        expected = hashlib.sha256(data).hexdigest()
        with patch.object(hashlib, "file_digest", create=True,
                          side_effect=AssertionError("not available on Python 3.10")):
            self.assertEqual(build_linux.digest(self.cache), expected)
            self.assertEqual(hd_pack.archive_digest(self.cache), expected)


class SharedFontTests(unittest.TestCase):
    def test_only_the_two_pinned_font_names_are_cached(self):
        requests = [("Montserrat-Regular.otf", 20), ("unifont-10.0.05.ttf", 22),
                    ("unifont-10.0.05.ttf", 22), ("Montserrat-Regular.otf", 20),
                    ("unrelated.ttf", 18), ("unrelated.ttf", 18)]
        loaded = []

        def fake_loader(font, size):
            loaded.append((font, size))
            return object()

        def fake_script(*args, **kwargs):
            first, second, repeated_second, repeated_first, unrelated, next_unrelated = [
                render_shared_font.ImageFont.truetype(*request) for request in requests]
            self.assertIs(first, repeated_first)
            self.assertIs(second, repeated_second)
            self.assertIsNot(unrelated, next_unrelated)

        with patch.object(render_shared_font.ImageFont, "truetype", fake_loader), patch.object(
            render_shared_font.runpy, "run_path", side_effect=fake_script
        ) as run:
            render_shared_font.render("create_png.py")
            run.assert_called_once_with("create_png.py", run_name="__main__")
            self.assertIs(render_shared_font.ImageFont.truetype, fake_loader)
        self.assertEqual(loaded, [requests[i] for i in (0, 1, 4, 5)])


if __name__ == "__main__":
    unittest.main()
