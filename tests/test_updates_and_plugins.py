import json
from pathlib import Path
import unittest

from autocut.updates import normalize_tag, parse_release


class UpdateAndPluginTests(unittest.TestCase):
    def test_parse_release_is_read_only_and_validates_tag(self):
        release = parse_release({
            "tag_name": "v0.2.0",
            "html_url": "https://github.com/yuchen0x1/AutoCut-AI/releases/tag/v0.2.0",
            "assets": [{"name": "AutoCut-AI-v0.2.0-windows-x64-portable.zip", "size": 10, "browser_download_url": "https://example.invalid"}],
            "draft": False,
        })
        self.assertEqual(release["version"], "0.2.0")
        self.assertEqual(release["assets"][0]["name"], "AutoCut-AI-v0.2.0-windows-x64-portable.zip")

    def test_rejects_non_semantic_tag(self):
        with self.assertRaises(Exception):
            normalize_tag("latest-build")

    def test_plugin_declarations_are_data_only(self):
        schema = json.loads(Path("plugins/plugin.schema.json").read_text(encoding="utf-8"))
        strategies = json.loads(Path("plugins/strategies.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        for plugin in strategies["plugins"]:
            self.assertFalse(plugin["execution"]["third_party_code"])
            self.assertTrue(plugin["unsupported_capabilities"])


if __name__ == "__main__":
    unittest.main()
