"""Safety tests for the Jianying boundary; native UI evidence is separate."""

import json
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from autocut.jianying import (
    JianyingError,
    _custom_draft_root,
    _executable_from_command,
    _list_drafts,
    _window_selector,
    assert_native_compatibility,
    capability_map,
    detect_jianying,
    generate_draft,
    native_compatibility_status,
    read_draft,
)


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

    def test_extracts_executable_from_registry_commands(self):
        self.assertEqual(
            _executable_from_command(r'"D:\JianyingPro\uninst.exe"'),
            Path(r"D:\JianyingPro\uninst.exe"),
        )
        self.assertEqual(
            _executable_from_command(r"D:\JianyingPro\uninst.exe,0"),
            Path(r"D:\JianyingPro\uninst.exe"),
        )

    def test_detects_root_and_versioned_executables_from_registry_root(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            install_root = base / "JianyingPro"
            versioned = install_root / "11.8.6.14891"
            versioned.mkdir(parents=True)
            launcher = install_root / "JianyingPro.exe"
            version_executable = versioned / "JianyingPro.exe"
            launcher.write_bytes(b"launcher")
            version_executable.write_bytes(b"versioned")
            draft_root = base / "JianyingPro Drafts"
            project = draft_root / "Existing"
            timeline = project / "Timelines" / "timeline-id"
            timeline.mkdir(parents=True)
            (timeline / "draft_content.json").write_bytes(b"opaque-native-payload")

            registry = [{
                "name": "剪映专业版",
                "version": "11.8.6.14891",
                "location": "",
                "icon": str(install_root / "uninst.exe"),
                "uninstall": f'"{install_root / "uninst.exe"}"',
                "quiet_uninstall": "",
            }]
            with (
                patch("autocut.jianying._registry_installs", return_value=registry),
                patch("autocut.jianying._installation_roots", return_value=[install_root]),
                patch(
                    "autocut.jianying._candidate_executables",
                    side_effect=lambda root: (
                        [launcher, version_executable] if root == install_root else []
                    ),
                ),
                patch("autocut.jianying._custom_draft_root", return_value=draft_root),
            ):
                result = detect_jianying()

            self.assertTrue(result["installed"])
            self.assertEqual(result["version"], "11.8.6.14891")
            self.assertEqual(result["installation_root"], str(install_root))
            self.assertEqual(result["launcher_executable"], str(launcher))
            self.assertEqual(result["executable"], str(version_executable))
            self.assertIn(str(launcher), result["executables"])
            self.assertIn(str(version_executable), result["executables"])
            self.assertEqual(len(result["drafts"]), 1)
            self.assertEqual(result["drafts"][0]["format"], "opaque")
            self.assertTrue(result["drafts"][0]["read_only"])
            self.assertEqual(
                result["drafts"][0]["timeline_content_paths"],
                [str(timeline / "draft_content.json")],
            )

    def test_lists_nested_native_draft_without_opening_it(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "Project"
            content = project / "Timelines" / "id" / "draft_content.json"
            content.parent.mkdir(parents=True)
            content.write_bytes(b"\x00opaque")
            drafts = _list_drafts(root)
            self.assertEqual(len(drafts), 1)
            self.assertEqual(drafts[0]["path"], str(project))
            self.assertEqual(drafts[0]["content_path"], str(content))
            self.assertEqual(drafts[0]["format"], "opaque")

    def test_refuses_to_write_inside_active_draft_root(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            draft_root = base / "JianyingPro Drafts"
            draft_root.mkdir()
            target = draft_root / "new-project"
            installation = {
                "draft_root": str(draft_root),
                "installation_root": str(base / "JianyingPro"),
                "user_data": str(base / "User Data"),
            }
            with patch("autocut.jianying.detect_jianying", return_value=installation):
                with self.assertRaises(JianyingError) as raised:
                    generate_draft({}, target)
            self.assertEqual(raised.exception.code, "JIANYING_DRAFT_ROOT_PROTECTED")
            self.assertFalse(target.exists())

    def test_refuses_to_write_inside_installation_root(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            install_root = base / "JianyingPro"
            install_root.mkdir()
            target = install_root / "new-project"
            installation = {
                "draft_root": str(base / "Drafts"),
                "installation_root": str(install_root),
                "user_data": str(base / "User Data"),
            }
            with patch("autocut.jianying.detect_jianying", return_value=installation):
                with self.assertRaises(JianyingError) as raised:
                    generate_draft({}, target)
            self.assertEqual(raised.exception.code, "JIANYING_INSTALLATION_PROTECTED")
            self.assertFalse(target.exists())

    def test_version_gate_does_not_promote_unverified_version(self):
        status = native_compatibility_status("11.8.6.14891")
        self.assertEqual(status["status"], "unverified")
        self.assertEqual(status["native_verified"], "false")
        with self.assertRaises(JianyingError) as raised:
            assert_native_compatibility("11.8.6.14891")
        self.assertEqual(raised.exception.code, "JIANYING_VERSION_UNVERIFIED")

    def test_uia_selectors_are_stable_for_known_windows(self):
        class Window:
            AutomationId = "MainWindow"
            ProcessId = 0

        selector, source = _window_selector(Window(), None)
        self.assertEqual(selector, "editor")
        self.assertEqual(source, "automation_id")

    @unittest.skipUnless(importlib.util.find_spec("pyJianYingDraft"), "optional draft dependency missing")
    def test_generated_draft_has_verified_backup_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            source = base / "source.png"
            try:
                from PIL import Image

                Image.new("RGB", (16, 16), "#202830").save(source)
            except ImportError:
                self.skipTest("Pillow is required for the image fixture")
            target = base / "independent" / "generated-draft"
            installation = {
                "draft_root": str(base / "JianyingPro Drafts"),
                "installation_root": str(base / "JianyingPro"),
                "user_data": str(base / "User Data"),
            }
            project = {
                "id": "11111111-1111-4111-8111-111111111111",
                "name": "AutoCut Test",
                "media": [{
                    "id": "image",
                    "path": str(source),
                    "kind": "image",
                    "duration": 2.0,
                }],
                "timeline": {
                    "width": 1920,
                    "height": 1080,
                    "fps": 30,
                    "clips": [{
                        "id": "clip",
                        "media_id": "image",
                        "start": 0,
                        "duration": 2,
                        "source_start": 0,
                        "speed": 1,
                        "volume": 1,
                    }],
                    "subtitles": [],
                    "music": [],
                },
            }
            with patch("autocut.jianying.detect_jianying", return_value=installation):
                result = generate_draft(project, target)

            self.assertTrue(target.is_dir())
            self.assertTrue(Path(result["content_path"]).is_file())
            manifest = json.loads(Path(result["backup_manifest"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["format"], "autocut-backup-v1")
            self.assertEqual({entry["name"] for entry in manifest["files"]}, {
                "draft_content.json", "draft_meta_info.json"
            })
            for entry in manifest["files"]:
                backup_file = Path(result["backup"]) / entry["name"]
                self.assertTrue(backup_file.is_file())
                self.assertEqual(entry["bytes"], backup_file.stat().st_size)

    def test_unverified_native_support_is_honest(self):
        caps = capability_map()
        self.assertEqual(caps["native_export"]["status"], "unverified")
        self.assertEqual(caps["read_protected_draft"]["status"], "unsupported")


if __name__ == "__main__":
    unittest.main()
