from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autoclaude_continue import attachments
from autoclaude_continue.attachments import (
    ALL_EXTENSIONS,
    attachment_metadata,
    build_terminal_message,
    describe_attachment,
    manifest_hash,
    provider_capability,
    validate_attachment,
)


def _attachment_tempdir():
    # Attachment fixtures must live on a real path (no junctioned parent);
    # some CI temp directories resolve through a junction and are rejected.
    return tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent)


class AttachmentValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = _attachment_tempdir()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.image = self.root / "shot.png"
        self.image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        self.pdf = self.root / "report.pdf"
        self.pdf.write_bytes(b"%PDF-1.4 fake")
        self.code = self.root / "main.py"
        self.code.write_text("print('hi')\n", encoding="utf-8")
        self.exe = self.root / "tool.exe"
        self.exe.write_bytes(b"MZ")

    def test_provider_capabilities_are_explicit(self):
        claude = provider_capability("claude")
        self.assertTrue(claude["images"])
        self.assertFalse(claude["documents"])
        self.assertIn(".png", claude["extensions"])
        self.assertNotIn(".pdf", claude["extensions"])
        terminal = provider_capability("terminal")
        self.assertFalse(terminal["images"])
        self.assertFalse(terminal["documents"])
        self.assertEqual(terminal["extensions"], [])
        self.assertIn("path", terminal["note"].lower())

    def test_image_is_valid_for_claude_and_described_without_contents(self):
        info, reason = validate_attachment(self.image, provider="claude")
        self.assertEqual(reason, "")
        assert info is not None
        self.assertTrue(info.supported)
        self.assertEqual(info.kind, "image")
        self.assertEqual(info.extension, ".png")
        meta = describe_attachment(self.image, provider="claude")
        self.assertEqual(meta["name"], "shot.png")
        self.assertTrue(meta["supported"])
        self.assertGreater(meta["size"], 0)
        self.assertNotIn("content", meta)

    def test_document_is_metadatable_but_not_supported_for_automatic_send(self):
        info, reason = validate_attachment(self.pdf, provider="claude")
        self.assertIsNone(info)
        self.assertIn("manually", reason.lower())
        info, reason = validate_attachment(
            self.pdf, provider="claude", require_provider_support=False
        )
        assert info is not None
        self.assertFalse(info.supported)
        meta = describe_attachment(self.pdf, provider="claude")
        self.assertFalse(meta["supported"])
        self.assertEqual(meta["kind"], "document")

    def test_code_and_documents_are_known_extensions(self):
        for ext in (".pdf", ".docx", ".txt", ".md", ".csv", ".json", ".xlsx", ".py", ".ts"):
            self.assertIn(ext, ALL_EXTENSIONS)
        self.assertTrue(describe_attachment(self.code, provider="claude")["exists"])

    def test_unsupported_extension_and_missing_file_are_rejected(self):
        info, reason = validate_attachment(
            self.exe, provider="claude", require_provider_support=False
        )
        self.assertIsNone(info)
        self.assertIn("unsupported", reason.lower())
        info, reason = validate_attachment(
            self.root / "missing.png", provider="claude"
        )
        self.assertIsNone(info)
        self.assertTrue(reason)

    def test_size_limit_is_enforced(self):
        info, reason = validate_attachment(self.image, max_bytes=4)
        self.assertIsNone(info)
        self.assertIn("larger", reason.lower())

    def test_path_traversal_and_symlinks_are_rejected(self):
        nested = self.root / "sub"
        nested.mkdir()
        traversal = str(nested / ".." / "shot.png")
        self.assertIsNone(attachments.is_safe_attachment_file(traversal))
        self.assertIsNone(attachments.is_safe_attachment_file(str(self.image) + "\x00"))

        link = self.root / "link.png"
        try:
            os.symlink(self.image, link)
        except (OSError, NotImplementedError):
            link = None
        if link is not None:
            self.assertIsNone(attachments.is_safe_attachment_file(link))
            info, _ = validate_attachment(link, provider="claude")
            self.assertIsNone(info)
        # A clean copy is accepted.
        self.assertEqual(
            attachments.is_safe_attachment_file(self.image),
            self.image.resolve(),
        )

    def test_directory_is_not_a_file(self):
        self.assertIsNone(attachments.is_safe_attachment_file(self.root))

    def test_manifest_hash_is_order_independent_and_avoids_paths(self):
        other = self.root / "second.png"
        other.write_bytes(b"abc")
        first = manifest_hash([self.image, other])
        second = manifest_hash([other, self.image])
        self.assertEqual(first, second)
        self.assertNotIn(str(self.root), first)
        self.assertNotEqual(first, manifest_hash([self.image]))

    def test_attachment_metadata_reports_missing_files(self):
        meta = attachment_metadata([self.root / "gone.pdf"], provider="claude")
        self.assertEqual(len(meta), 1)
        self.assertFalse(meta[0]["exists"])
        self.assertFalse(meta[0]["supported"])

    def test_terminal_path_mode_is_explicit_and_quotes_paths(self):
        message, error = build_terminal_message("continue", [self.image], False)
        self.assertEqual(message, "")
        self.assertIn("Include file paths", error)

        message, error = build_terminal_message("continue", [self.image], True)
        self.assertEqual(error, "")
        self.assertIn("continue", message)
        self.assertIn(str(self.image.resolve()), message)
        self.assertIn("not uploaded", message)
        self.assertIn("continue", message.splitlines()[0])

    def test_terminal_path_mode_rejects_missing_files(self):
        message, error = build_terminal_message(
            "continue", [self.root / "missing.pdf"], True
        )
        self.assertEqual(message, "")
        self.assertTrue(error)

    def test_terminal_mode_does_not_allow_traversal_paths(self):
        nested = self.root / "sub"
        nested.mkdir()
        message, error = build_terminal_message(
            "continue", [str(nested / ".." / "shot.png")], True
        )
        self.assertEqual(message, "")
        self.assertTrue(error)


if __name__ == "__main__":
    unittest.main()
