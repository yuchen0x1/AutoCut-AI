"""Safety tests for the Jianying boundary; native UI evidence is separate."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from autocut.jianying import JianyingError, _custom_draft_root, capability_map, generate_draft, read_draft


class JianyingTests(unittest.TestCase):
    def test_reads_plaintext_draft(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "draft_content.json"
            path.write_text(json.dumps({"tracks": [], "materials": {}}), encoding="utf-8")
            self.assertEqual(read_draft(folder)["tracks"], [])

    def test_protected_native_draft_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "draft_content.json"
            path.write_bytes(b"opaque-not-json")
            with self.assertRaises(JianyingError) as raised:
                read_draft(folder)
            self.assertEqual(raised.exception.code, "UNSUPPORTED_DRAFT_FORMAT")
            self.assertEqual(path.read_bytes(), b"opaque-not-json")

    def test_invalid_structure_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "draft_content.json"
            path.write_text('{"other": []}', encoding="utf-8")
            with self.assertRaises(JianyingError) as raised:
                read_draft(path)
            self.assertEqual(raised.exception.code, "INVALID_DRAFT_STRUCTURE")

    def test_existing_destination_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sentinel.txt"
            path.write_text("original", encoding="utf-8")
            with self.assertRaises(JianyingError) as raised:
                generate_draft({}, folder)
            self.assertEqual(raised.exception.code, "DESTINATION_EXISTS")
            self.assertEqual(path.read_text(), "original")

    def test_relative_destination_fails(self):
        with self.assertRaises(JianyingError) as raised:
            generate_draft({}, "relative-draft")
        self.assertEqual(raised.exception.code, "ABSOLUTE_PATH_REQUIRED")

    def test_missing_media_fails_before_directory_creation(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "new-draft"
            project = {"media": [], "timeline": {"clips": [{"media_id": "missing", "duration": 2}]}}
            with self.assertRaises(JianyingError) as raised:
                generate_draft(project, target)
            self.assertEqual(raised.exception.code, "MISSING_MEDIA")
            self.assertFalse(target.exists())

    def test_source_bounds_fail_before_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "fixture.mp4"
            source.write_bytes(b"only validation reads the path")
            project = {"media": [{"id": "m", "path": str(source), "duration": 1, "kind": "video"}],
                       "timeline": {"clips": [{"media_id": "m", "duration": 2}]}}
            with self.assertRaises(JianyingError) as raised:
                generate_draft(project, Path(folder) / "new")
            self.assertEqual(raised.exception.code, "SOURCE_RANGE_EXCEEDED")

    def test_reads_only_custom_path_from_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "Config"
            config.mkdir()
            (config / "globalSetting").write_text("[General]\ncurrentCustomDraftPath=D:\\\\Drafts\n", encoding="utf-8")
            self.assertEqual(str(_custom_draft_root(Path(folder))), r"D:\Drafts")

    def test_unverified_native_support_is_honest(self):
        caps = capability_map()
        self.assertEqual(caps["native_export"]["status"], "unverified")
        self.assertEqual(caps["read_protected_draft"]["status"], "unsupported")


if __name__ == "__main__":
    unittest.main()
