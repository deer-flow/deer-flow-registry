import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import build


class CatalogTests(unittest.TestCase):
    def enrich(self, **metadata):
        entry = {
            "kind": "extension",
            "id": "owner/demo",
            "repository_url": "https://github.com/owner/demo",
            "documentation": {"manifest_path": "demo/deerflow-extension.json"},
        }
        manifest = {"locales": {"en-US": {"title": "Demo", "description": "Example"}}, **metadata}
        with patch.object(build, "fetch_json", return_value=manifest), patch.object(build, "extension_metadata", return_value=None):
            return build.enrich(entry)

    def test_discovery_fields_preserve_registry_identity(self):
        entry = self.enrich(id="community.demo", icon="book-open")
        self.assertEqual(entry["id"], "owner/demo")
        self.assertEqual(entry["namespace"], "community.demo")
        self.assertEqual(entry["icon"], "book-open")

    def test_documentation_only_id_and_optional_icon(self):
        entry = self.enrich(id="catalog/demoCase")
        self.assertEqual(entry["namespace"], "catalog/demoCase")
        self.assertNotIn("icon", entry)

    def test_invalid_metadata(self):
        for fields in ({}, {"id": "bad id"}, {"id": "demo", "icon": "https://example.org/icon"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.enrich(**fields)

    def test_generated_fields_cannot_be_submitted(self):
        for key in ("namespace", "icon"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "generated"):
                build.validate({key: "demo"}, "extensions")

    def test_duplicate_namespaces_report_both_repositories(self):
        with self.assertRaisesRegex(ValueError, "owner/demo and other/demo"):
            build.check_namespaces([{"id": owner + "/demo", "namespace": "demo"} for owner in ("owner", "other")])

    def test_no_manifest_keeps_existing_shape(self):
        entries = [{"kind": kind} for kind in ("extension", "skill_pack", "mcp")]
        with patch.object(build, "extension_metadata", return_value=None):
            for entry in entries:
                build.enrich(entry)
                self.assertNotIn("namespace", entry)
                self.assertNotIn("icon", entry)
        build.check_namespaces(entries)

    def test_main_build_includes_insights_but_pull_request_does_not(self):
        entries = [{"name": "Example", "kind": "extension"}]
        for event, ref, expected in (("schedule", "refs/heads/main", True),
                                      ("pull_request", "refs/pull/1/merge", False)):
            with self.subTest(event=event), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "site").mkdir()
                with patch.object(build, "ROOT", root), patch.object(build, "read_entries", return_value=entries), patch.object(build, "enrich", side_effect=lambda entry: entry), patch("sys.argv", ["build.py"]), patch.dict(build.os.environ, {"GITHUB_ACTIONS": "true", "GITHUB_REF": ref, "GITHUB_EVENT_NAME": event}, clear=True), patch.object(build.publish_insights, "publish") as publish:
                    build.main()
                    if expected:
                        publish.assert_called_once_with(entries, root / "dist")
                    else:
                        publish.assert_not_called()
