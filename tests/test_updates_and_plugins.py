import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

from autocut.updates import UpdateError, check_for_update, normalize_tag, parse_release


def release_payload(tag="v0.2.0", repository="yuchen0x1/AutoCut-AI"):
    name = f"AutoCut-AI-{tag}-windows-x64-portable.zip"
    return {
        "tag_name": tag,
        "html_url": f"https://github.com/{repository}/releases/tag/{tag}",
        "assets": [{"name": name, "size": 10,
                    "browser_download_url": f"https://github.com/{repository}/releases/download/{tag}/{name}"}],
        "draft": False,
        "prerelease": False,
    }


class UpdateAndPluginTests(unittest.TestCase):
    def test_parse_release_is_read_only_and_validates_tag(self):
        payload = release_payload()
        original = json.loads(json.dumps(payload))
        release = parse_release(payload)
        self.assertEqual(release["version"], "0.2.0")
        self.assertEqual(release["assets"][0]["name"], "AutoCut-AI-v0.2.0-windows-x64-portable.zip")
        self.assertEqual(payload, original)

    def test_rejects_non_semantic_tag(self):
        for tag in ("latest-build", "vv0.2.0", "01.2.3", "1.2.3.4", "1.2.3-01", "1.2.3-"):
            with self.subTest(tag=tag), self.assertRaises(UpdateError) as raised:
                normalize_tag(tag)
            self.assertEqual(raised.exception.code, "INVALID_RELEASE_TAG")

    def test_legacy_version_discovers_latest_stable_release(self):
        response = httpx.Response(200, json=release_payload("v0.1.0"))
        with patch("autocut.updates.httpx.get", return_value=response) as query:
            release = check_for_update(current_version="0.0.0")
        self.assertTrue(release["update_available"])
        self.assertEqual(release["current_version"], "0.0.0")
        self.assertEqual(release["version"], "0.1.0")
        self.assertEqual(query.call_args.args[0], "https://api.github.com/repos/yuchen0x1/AutoCut-AI/releases/latest")

    def test_semantic_comparison_handles_prereleases_and_build_metadata(self):
        for current, latest, expected in (("0.2.0-rc.1", "v0.2.0", True),
                                          ("0.2.0", "v0.2.0+build.2", False),
                                          ("0.10.0", "v0.2.0", False),
                                          ("0.2.0", "v0.10.0", True)):
            with self.subTest(current=current, latest=latest):
                with patch("autocut.updates.httpx.get", return_value=httpx.Response(200, json=release_payload(latest))):
                    self.assertEqual(check_for_update(current_version=current)["update_available"], expected)

    def test_default_current_version_uses_application_version(self):
        with patch("autocut.updates.APP_VERSION", "0.0.0"), patch(
                "autocut.updates.httpx.get", return_value=httpx.Response(200, json=release_payload())):
            self.assertTrue(check_for_update()["update_available"])

    def test_rejects_drafts_and_prereleases(self):
        for changes, code in (({"draft": True}, "DRAFT_RELEASE"),
                              ({"prerelease": True}, "PRERELEASE_RELEASE"),
                              ({"tag_name": "v0.3.0-rc.1"}, "PRERELEASE_RELEASE")):
            payload = {**release_payload(), **changes}
            with self.subTest(changes=changes), self.assertRaises(UpdateError) as raised:
                parse_release(payload)
            self.assertEqual(raised.exception.code, code)

    def test_rejects_untrusted_release_and_asset_links(self):
        base = "https://github.com/yuchen0x1/AutoCut-AI/releases"
        bad_links = ("https://example.invalid/payload.zip",
                     "https://github.com.evil.invalid/yuchen0x1/AutoCut-AI/releases/tag/v0.2.0",
                     "https://github.com@evil.invalid/yuchen0x1/AutoCut-AI/releases/tag/v0.2.0",
                     f"{base}/tag/v0.1.0", f"{base}/tag/v0.2.0?redirect=evil",
                     f"{base}/tag/v0.2.0#fragment", f"http://github.com/yuchen0x1/AutoCut-AI/releases/tag/v0.2.0")
        for link in bad_links:
            with self.subTest(link=link), self.assertRaises(UpdateError) as raised:
                parse_release({**release_payload(), "html_url": link})
            self.assertEqual(raised.exception.code, "UNTRUSTED_RELEASE_URL")
        for link in ("https://evil.invalid/payload.zip",
                     f"{base}/download/v0.1.0/AutoCut-AI-v0.2.0-windows-x64-portable.zip",
                     f"{base}/download/v0.2.0/another-file.zip",
                     "https://github.com/another/repository/releases/download/v0.2.0/payload.zip"):
            payload = release_payload()
            payload["assets"][0]["browser_download_url"] = link
            with self.subTest(link=link), self.assertRaises(UpdateError) as raised:
                parse_release(payload)
            self.assertEqual(raised.exception.code, "UNTRUSTED_RELEASE_URL")

    def test_checks_links_against_custom_repository(self):
        payload = release_payload(repository="another/project")
        with patch("autocut.updates.httpx.get", return_value=httpx.Response(200, json=payload)):
            self.assertTrue(check_for_update(repository="another/project", current_version="0.0.0")["update_available"])

    def test_invalid_repository_or_current_version_never_queries_network(self):
        with patch("autocut.updates.httpx.get") as query:
            for repository in ("../repository", "owner/..", "https://github.com/owner/repository", ""):
                with self.subTest(repository=repository), self.assertRaises(UpdateError):
                    check_for_update(repository=repository)
            with self.assertRaises(UpdateError):
                check_for_update(current_version="broken")
        query.assert_not_called()

    def test_rejects_malformed_assets(self):
        for assets in ({}, [None], [{"name": "../payload.zip", "size": 1}],
                       [{"name": "payload.zip", "size": True}], [{"name": "payload.zip", "size": -1}]):
            with self.subTest(assets=assets), self.assertRaises(UpdateError) as raised:
                parse_release({**release_payload(), "assets": assets})
            self.assertEqual(raised.exception.code, "INVALID_RELEASE_RESPONSE")

    def test_network_and_http_failures_have_stable_error_codes(self):
        for status, code in ((404, "RELEASE_NOT_FOUND"), (403, "GITHUB_RATE_LIMITED"), (500, "UPDATE_QUERY_FAILED")):
            with self.subTest(status=status), patch("autocut.updates.httpx.get", return_value=httpx.Response(status)):
                with self.assertRaises(UpdateError) as raised:
                    check_for_update()
                self.assertEqual(raised.exception.code, code)
        with patch("autocut.updates.httpx.get", side_effect=httpx.ConnectError("offline")):
            with self.assertRaises(UpdateError) as raised:
                check_for_update()
            self.assertEqual(raised.exception.code, "UPDATE_NETWORK_FAILED")
        with patch("autocut.updates.httpx.get", return_value=httpx.Response(200, text="not JSON")):
            with self.assertRaises(UpdateError) as raised:
                check_for_update()
            self.assertEqual(raised.exception.code, "INVALID_RELEASE_RESPONSE")

    @unittest.skipUnless(sys.platform == "win32", "Windows packaging script")
    def test_windows_build_rejects_mismatched_or_unsafe_version_before_deleting_output(self):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if not shell:
            self.skipTest("PowerShell is unavailable")
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="autocut-build-test-") as folder:
            root = Path(folder)
            (root / "scripts").mkdir()
            shutil.copy2(source / "scripts/build_windows.ps1", root / "scripts/build_windows.ps1")
            (root / "autocut").mkdir()
            (root / "autocut/__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
            (root / "pyproject.toml").write_text('[project]\nversion = "0.2.0"\n', encoding="utf-8")
            sentinel = root / "dist/AutoCut-AI-0.3.0-windows-x64/keep.txt"
            sentinel.parent.mkdir(parents=True)
            sentinel.write_text("previous successful build", encoding="utf-8")
            for version, message in (("0.3.0", "Version mismatch"), ("../outside", "stable semantic version")):
                result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File",
                                         str(root / "scripts/build_windows.ps1"), "-Python", sys.executable,
                                         "-Version", version], cwd=source.parent, capture_output=True,
                                        text=True, encoding="utf-8", errors="replace", timeout=30)
                with self.subTest(version=version):
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
                    self.assertEqual(sentinel.read_text(encoding="utf-8"), "previous successful build")
                    self.assertFalse((root / "build").exists())

    def test_plugin_declarations_are_data_only(self):
        schema = json.loads(Path("plugins/plugin.schema.json").read_text(encoding="utf-8"))
        strategies = json.loads(Path("plugins/strategies.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        for plugin in strategies["plugins"]:
            self.assertFalse(plugin["execution"]["third_party_code"])
            self.assertTrue(plugin["unsupported_capabilities"])


if __name__ == "__main__":
    unittest.main()
