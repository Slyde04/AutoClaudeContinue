"""Tests for the update checker / installer downloader."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from autoclaude_continue import updater
from autoclaude_continue.updater import (
    UpdateChecker,
    installer_asset_name,
    is_newer_version,
    parse_release,
    parse_version,
)


VERSION = "1.9.0"


def _payload(
    version: str = VERSION,
    *,
    tag: str | None = None,
    content: bytes = b"installer-bytes",
    digest: str | None = "auto",
    asset_name: str | None = None,
    asset_url: str | None = None,
    asset_size: int | None = None,
    draft: bool = False,
    prerelease: bool = False,
    notes: str = "Fixes and improvements.",
) -> dict:
    name = asset_name or installer_asset_name(version)
    if digest == "auto":
        digest = "sha256:" + hashlib.sha256(content).hexdigest()
    url = asset_url or (
        "https://github.com/Slyde04/AutoClaudeContinue/releases/download/"
        f"v{version}/{name}"
    )
    return {
        "tag_name": tag if tag is not None else f"v{version}",
        "name": f"AutoClaudeContinue {version}",
        "draft": draft,
        "prerelease": prerelease,
        "published_at": "2026-12-30T00:00:00Z",
        "html_url": f"https://github.com/Slyde04/AutoClaudeContinue/releases/tag/v{version}",
        "body": notes,
        "assets": [
            {
                "name": f"AutoClaudeContinue-{version}-source.zip",
                "browser_download_url": "https://github.com/Slyde04/AutoClaudeContinue/releases/download/"
                f"v{version}/AutoClaudeContinue-{version}-source.zip",
                "size": 100,
                "digest": digest,
            },
            {
                "name": name,
                "browser_download_url": url,
                "size": asset_size if asset_size is not None else len(content),
                "digest": digest,
            },
        ],
    }


class FakeResponse:
    def __init__(
        self,
        content: bytes = b"",
        *,
        status: int = 200,
        final_url: str | None = None,
        chunk_size: int | None = None,
    ) -> None:
        self._content = content
        self._offset = 0
        self.status = status
        self._final_url = final_url
        self._chunk_size = chunk_size

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def geturl(self) -> str:
        return self._final_url or "https://github.com/Slyde04/AutoClaudeContinue/releases/download/v1.9.0/file.exe"

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = len(self._content) - self._offset
        if self._chunk_size is not None:
            size = min(size, self._chunk_size)
        chunk = self._content[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


class FakeOpener:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[tuple[object, float]] = []

    def __call__(self, request, timeout=None):
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        response = self.response
        if callable(response):
            response = response(request)
        return response


def _digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


class VersionTests(unittest.TestCase):
    def test_parse_and_compare_versions(self):
        self.assertEqual(parse_version("v1.5.0"), (1, 5, 0))
        self.assertEqual(parse_version("1.10.2"), (1, 10, 2))
        self.assertIsNone(parse_version(""))
        self.assertIsNone(parse_version("latest"))
        self.assertIsNone(parse_version("1.6"))
        self.assertIsNone(parse_version("1.6.0-beta.1"))
        self.assertTrue(is_newer_version("1.6.0", "1.5.0"))
        self.assertTrue(is_newer_version("v1.10.0", "1.9.9"))
        self.assertTrue(is_newer_version("2.0.0", "1.99.99"))
        self.assertFalse(is_newer_version("1.5.0", "1.5.0"))
        self.assertFalse(is_newer_version("1.4.9", "1.5.0"))
        self.assertFalse(is_newer_version("garbage", "1.5.0"))


class ParseReleaseTests(unittest.TestCase):
    def test_parses_installer_asset_and_digest(self):
        content = b"installer"
        info = parse_release(_payload(content=content))
        self.assertEqual(info.version, "1.9.0")
        self.assertEqual(info.asset_name, "AutoClaudeContinue_1.9.0_x64-setup.exe")
        self.assertEqual(info.asset_size, len(content))
        self.assertEqual(info.asset_digest, _digest(content))
        self.assertEqual(info.published_at, "2026-12-30T00:00:00Z")
        self.assertIn("Fixes and improvements", info.notes)

    def test_rejects_draft_prerelease_and_bad_tags(self):
        with self.assertRaises(ValueError):
            parse_release(_payload(draft=True))
        with self.assertRaises(ValueError):
            parse_release(_payload(prerelease=True))
        with self.assertRaises(ValueError):
            parse_release(_payload(tag="nightly"))
        with self.assertRaises(ValueError):
            parse_release(["not", "a", "dict"])

    def test_requires_exact_installer_asset(self):
        payload = _payload()
        payload["assets"] = [
            asset
            for asset in payload["assets"]
            if asset["name"] != installer_asset_name(VERSION)
        ]
        with self.assertRaises(ValueError) as caught:
            parse_release(payload)
        self.assertIn("installer", str(caught.exception).lower())

    def test_requires_valid_sha256_digest(self):
        for digest in (None, "", "md5:abc", "sha256:xyz"):
            with self.subTest(digest=digest):
                payload = _payload(digest=digest)
                with self.assertRaises(ValueError) as caught:
                    parse_release(payload)
                self.assertIn("digest", str(caught.exception).lower())

    def test_rejects_untrusted_download_url(self):
        for url in (
            "http://github.com/Slyde04/AutoClaudeContinue/releases/download/v1.9.0/x.exe",
            "https://evil.example/AutoClaudeContinue_1.9.0_x64-setup.exe",
            "https://github.com/other/repo/releases/download/v1.9.0/"
            "AutoClaudeContinue_1.9.0_x64-setup.exe",
            "https://github.com/Slyde04/AutoClaudeContinue/releases/download/v1.9.0/other.exe",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    parse_release(_payload(asset_url=url))

    def test_notes_are_sanitized_and_bounded(self):
        payload = _payload(notes="\x00hello\r\n" + "x" * 2000)
        info = parse_release(payload)
        self.assertNotIn("\x00", info.notes)
        self.assertLessEqual(len(info.notes), 600)


class UpdateCheckerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.content = b"verified-installer-content"
        self.payload = _payload(content=self.content)
        self.fetches: list[str] = []

    def checker(self, payload=None, opener=None, current="1.5.0") -> UpdateChecker:
        def fetch(url: str):
            self.fetches.append(url)
            value = payload if payload is not None else self.payload
            if callable(value):
                return value(url)
            return value

        return UpdateChecker(
            current_version=current,
            data_dir=self.root,
            fetch_json=fetch,
            open_url=opener or FakeOpener(FakeResponse(self.content)),
        )

    def test_check_reports_available_update_and_emits_states(self):
        checker = self.checker()
        seen: list[dict] = []
        checker.set_listener(seen.append)
        state = checker.check()
        self.assertEqual(state["status"], "available")
        self.assertTrue(state["available"])
        self.assertFalse(state["downloaded"])
        self.assertEqual(state["current_version"], "1.5.0")
        self.assertEqual(state["latest_version"], "1.9.0")
        self.assertEqual(
            state["asset_name"], "AutoClaudeContinue_1.9.0_x64-setup.exe"
        )
        self.assertEqual(state["asset_digest"], _digest(self.content))
        self.assertEqual(seen[0]["status"], "checking")
        self.assertEqual(seen[-1]["status"], "available")
        self.assertEqual(self.fetches, [updater.RELEASES_API])
        self.assertNotIn(str(self.root), json.dumps(state))

    def test_check_reports_up_to_date_and_older_releases(self):
        for version in ("1.5.0", "1.4.9"):
            with self.subTest(version=version):
                checker = self.checker(payload=_payload(version=version))
                state = checker.check()
                self.assertEqual(state["status"], "up_to_date")
                self.assertFalse(state["available"])
                self.assertEqual(state["latest_version"], version)
                self.assertEqual(state["error"], "")

    def test_check_errors_are_safe(self):
        def fail(_url):
            raise OSError("secret http://127.0.0.1/path C:\\Users\\private")

        checker = self.checker(payload=fail)
        state = checker.check()
        self.assertEqual(state["status"], "error")
        self.assertFalse(state["available"])
        self.assertIn("couldn't reach", state["error"].lower())
        self.assertNotIn("secret", state["error"])
        self.assertNotIn("C:\\Users", state["error"])

    def test_invalid_release_payload_reports_error(self):
        checker = self.checker(payload={"tag_name": "v1.9.0", "assets": []})
        state = checker.check()
        self.assertEqual(state["status"], "error")
        self.assertFalse(state["available"])
        self.assertIn("installer", state["error"].lower())

    def test_download_verifies_and_reuses_cached_installer(self):
        opener = FakeOpener(FakeResponse(self.content))
        checker = self.checker(opener=opener)
        checker.check()
        seen: list[dict] = []
        checker.set_listener(seen.append)
        state = checker.download()
        target = (
            self.root
            / "updates"
            / "AutoClaudeContinue_1.9.0_x64-setup.exe"
        )
        self.assertEqual(state["status"], "ready")
        self.assertTrue(state["available"])
        self.assertTrue(state["downloaded"])
        self.assertEqual(state["error"], "")
        self.assertEqual(target.read_bytes(), self.content)
        self.assertEqual(len(opener.calls), 1)
        self.assertEqual([item["status"] for item in seen], ["downloading", "ready"])
        self.assertNotIn(str(self.root), json.dumps(state))
        manifest_path = self.root / "updates" / "verified_update.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "1.9.0")
        self.assertEqual(
            manifest["asset_name"], "AutoClaudeContinue_1.9.0_x64-setup.exe"
        )
        self.assertEqual(manifest["asset_digest"], _digest(self.content))
        self.assertEqual(manifest["asset_size"], len(self.content))
        self.assertNotIn(str(self.root), manifest_path.read_text(encoding="utf-8"))
        request, timeout = opener.calls[0]
        self.assertEqual(request.full_url if hasattr(request, "full_url") else request.get_full_url(), self.payload["assets"][1]["browser_download_url"])
        self.assertGreater(timeout, 0)

        # A second click must reuse the verified file, not re-download it.
        state = checker.download()
        self.assertEqual(state["status"], "ready")
        self.assertEqual(len(opener.calls), 1)

    def test_download_digest_mismatch_fails_and_cleans_up(self):
        payload = _payload(content=self.content)
        for asset in payload["assets"]:
            if asset["name"] == installer_asset_name(VERSION):
                asset["digest"] = _digest(b"different-bytes")
        opener = FakeOpener(FakeResponse(self.content))
        checker = self.checker(payload=payload, opener=opener)
        checker.check()
        state = checker.download()
        self.assertTrue(state["available"])
        self.assertFalse(state["downloaded"])
        self.assertTrue(state["error"])
        updates = self.root / "updates"
        self.assertEqual(list(updates.glob("*")), [])
        self.assertFalse((updates / "verified_update.json").exists())

    def test_download_size_mismatch_and_truncated_stream_fail(self):
        payload = _payload(content=self.content)
        for asset in payload["assets"]:
            if asset["name"] == installer_asset_name(VERSION):
                asset["size"] = len(self.content) + 5
        opener = FakeOpener(FakeResponse(self.content))
        checker = self.checker(payload=payload, opener=opener)
        checker.check()
        state = checker.download()
        self.assertFalse(state["downloaded"])
        self.assertTrue(state["error"])
        self.assertEqual(list((self.root / "updates").glob("*")), [])

        # A server streaming more bytes than the release metadata claims fails.
        payload = _payload(content=self.content)
        opener = FakeOpener(FakeResponse(self.content + b"extra"))
        checker = self.checker(payload=payload, opener=opener)
        checker.check()
        state = checker.download()
        self.assertFalse(state["downloaded"])
        self.assertTrue(state["error"])
        self.assertEqual(list((self.root / "updates").glob("*")), [])

    def test_download_rejects_redirect_to_untrusted_host(self):
        content = self.content
        opener = FakeOpener(
            FakeResponse(content, final_url="https://evil.example/installer.exe")
        )
        checker = self.checker(opener=opener)
        checker.check()
        state = checker.download()
        self.assertFalse(state["downloaded"])
        self.assertTrue(state["error"])
        self.assertEqual(list((self.root / "updates").glob("*")), [])

    def test_download_without_available_update_is_refused(self):
        opener = FakeOpener(FakeResponse(self.content))
        checker = self.checker(opener=opener)
        state = checker.download()
        self.assertFalse(state["downloaded"])
        self.assertTrue(state["error"])
        self.assertEqual(opener.calls, [])


if __name__ == "__main__":
    unittest.main()
