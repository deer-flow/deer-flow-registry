import io
from contextlib import redirect_stderr
import unittest
from unittest.mock import patch

import plan_compatibility as plan


class HostDiscoveryTests(unittest.TestCase):
    def discover(self, version, commit="b", monitor=True):
        release = {"tag_name": "v3.0.0", "draft": False, "prerelease": False}
        project = io.BytesIO(f'[project]\nversion = "{version}"'.encode())
        with patch.object(plan, "fetch_json", side_effect=[release, {"sha": "a"}, {"sha": commit}]), \
                patch.object(plan, "urlopen", return_value=project):
            return plan.discover_hosts(monitor=monitor)

    def test_monitor_pins_stable_and_development_commits(self):
        self.assertEqual(self.discover("3.1.0-dev"), [
            {"host_version": "3.0.0", "host_ref": "a"},
            {"host_version": "3.1.0-dev", "host_ref": "b"},
        ])

    def test_monitor_distinguishes_two_commits_with_the_same_version(self):
        self.assertEqual(self.discover("3.0.0")[1]["suffix"], " (main)")
        self.assertEqual(len(self.discover("3.0.0", commit="a")), 1)
        self.assertEqual(len(self.discover("3.0.0", monitor=False)), 1)

    def test_invalid_main_version(self):
        with self.assertRaises(ValueError):
            self.discover("unknown")


class RegisteredWheelTests(unittest.TestCase):
    def setUp(self):
        self.entry = {
            "id": "owner/demo", "repository_url": "https://github.com/owner/demo",
            "distribution": {"package": "demo"},
            "compatibility": {
                "0.1.0": {"verified_hosts": [{"version": "2.2.0"}]},
                "0.1.1": {},
                "0.1.2rc1": {"verified_hosts": [{"version": "2.2.0"}]},
            },
        }

    def test_monitor_uses_latest_verified_registered_version(self):
        release = {"info": {"version": "0.1.0"}, "urls": [{"packagetype": "bdist_wheel", "yanked": False}]}
        with patch.object(plan, "fetch_json", return_value=release) as fetch:
            result = plan.matrix_entry(self.entry, "")
        self.assertEqual(result["version"], "0.1.0")
        fetch.assert_called_once_with("https://pypi.org/pypi/demo/0.1.0/json")

    def test_pr_can_test_exact_unverified_registered_version(self):
        release = {"info": {"version": "0.1.1"}, "urls": [{"packagetype": "bdist_wheel", "yanked": False}]}
        with patch.object(plan, "fetch_json", return_value=release):
            result = plan.matrix_entry(self.entry, "0.1.1")
        self.assertEqual(result["source_tag"], "v0.1.1")

    def test_changed_records_select_all_new_or_modified_stable_versions(self):
        old = {"compatibility": {"0.1.0": {}, "0.0.1": {}}}
        self.assertEqual(plan.versions_changed(old, self.entry), ["0.1.1", "0.1.0"])

    def test_metadata_only_changes_test_latest_registered(self):
        self.assertEqual(plan.versions_changed(self.entry, self.entry), ["0.1.1"])

    def test_monitor_skips_unverified_first_release(self):
        self.entry["compatibility"] = {"0.1.1": {}}
        with patch.object(plan, "fetch_json") as fetch:
            self.assertIsNone(plan.matrix_entry(self.entry, ""))
        fetch.assert_not_called()

    def test_explicit_registration_rejects_yanked_wheel(self):
        release = {"info": {"version": "0.1.1"}, "urls": [{"packagetype": "bdist_wheel", "yanked": True}]}
        with patch.object(plan, "fetch_json", return_value=release), self.assertRaisesRegex(ValueError, "no non-yanked wheel"):
            plan.matrix_entry(self.entry, "0.1.1")

    def test_monitor_warns_when_registered_verified_wheel_unavailable(self):
        release = {"info": {"version": "0.1.0"}, "urls": [{"packagetype": "bdist_wheel", "yanked": True}]}
        stderr = io.StringIO()
        with patch.object(plan, "fetch_json", return_value=release), redirect_stderr(stderr):
            self.assertIsNone(plan.matrix_entry(self.entry, ""))
        self.assertIn("demo", stderr.getvalue())
        self.assertIn("not tested", stderr.getvalue())
