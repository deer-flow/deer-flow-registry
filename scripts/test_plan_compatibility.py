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
                patch.object(plan, "fetch_bytes", return_value=project.getvalue()):
            return plan.discover_hosts(monitor=monitor)

    def test_monitor_pins_stable_and_development_commits(self):
        self.assertEqual(self.discover("3.1.0-dev"), [
            {"host_version": "3.0.0", "host_ref": "a"},
            {"host_version": "3.1.0-dev", "host_ref": "b", "current_main": True},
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

    def test_wheel_preflight_uses_only_unconditional_api_requirements(self):
        release = {"info": {"version": "0.1.1", "requires_dist": [
            "deerflow-extension-api>=0.2.13", "deerflow-extension-api<0.4; python_version<'3.12'",
            "other-package>=1",
        ]}, "urls": [{"packagetype": "bdist_wheel", "yanked": False}]}
        with patch.object(plan, "fetch_json", return_value=release):
            result = plan.matrix_entry(self.entry, "0.1.1")
        self.assertEqual(result["extension_api_requirements"], [">=0.2.13"])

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

class AdmissionPolicyTests(unittest.TestCase):
    def setUp(self):
        self.stable = {"host_version": "2.2.0", "host_ref": "a", "host_api": "0.2.9"}
        self.main = {"host_version": "2.3.0-dev", "host_ref": "b", "host_api": "0.2.16", "current_main": True}
        self.wheel = {"package": "demo", "version": "0.1.1", "extension_api_requirements": [">=0.2.13"]}

    def test_api_incompatible_stable_is_not_applicable_but_required_main_passes_to_test(self):
        rows = plan.plan_rows(self.wheel, {"required_hosts": ["current-main"]}, [self.stable, self.main])
        self.assertEqual([(r["required"], r["applicable"]) for r in rows], [(False, False), (True, True)])

    def test_required_incompatible_host_stays_required(self):
        rows = plan.plan_rows(self.wheel, {"required_hosts": ["2.2.0"]}, [self.stable, self.main])
        self.assertTrue(rows[0]["required"])
        self.assertFalse(rows[0]["applicable"])

    def test_historical_verification_is_not_a_required_claim(self):
        rows = plan.plan_rows(self.wheel, {"verified_hosts": [{"version": "2.3.0-dev"}]}, [self.stable, self.main])
        self.assertFalse(rows[1]["required"])

    def test_legacy_monitor_keeps_previously_verified_hosts_required(self):
        record = {"verified_hosts": [{"version": "2.3.0-dev", "host_commit": "c"*40}]}
        rows = plan.plan_rows(self.wheel, record, [self.stable, self.main], legacy_monitor=True)
        self.assertEqual([(r["required"], r["required_source"]) for r in rows],
                         [(False, None), (True, "legacy_monitor")])
        self.assertNotIn("required_hosts", record)

    def test_empty_explicit_claims_disable_legacy_monitor_fallback(self):
        record = {"required_hosts": [], "verified_hosts": [{"version": "2.3.0-dev"}]}
        rows = plan.plan_rows(self.wheel, record, [self.stable, self.main], legacy_monitor=True)
        self.assertEqual([r["required"] for r in rows], [False, False])

    def test_explicit_range_replaces_legacy_monitor_and_has_distinct_source(self):
        record = {"requires_deerflow": ">=2.2.0", "verified_hosts": [{"version": "2.3.0-dev"}]}
        rows = plan.plan_rows(self.wheel, record, [self.stable, self.main], legacy_monitor=True)
        self.assertEqual([(r["required"], r["required_source"]) for r in rows],
                         [(True, "declared"), (False, None)])

    def test_legacy_formal_evidence_does_not_claim_same_version_main(self):
        main = {**self.stable, "host_ref": "b", "suffix": " (main)", "current_main": True}
        rows = plan.plan_rows(self.wheel, {"verified_hosts": [{"version": "2.2.0"}]},
                             [self.stable, main], legacy_monitor=True)
        self.assertEqual([r["required"] for r in rows], [True, False])

    def test_required_formal_release_is_resolved_even_if_not_latest(self):
        with patch.object(plan, "formal_host", return_value={"host_version":"2.1.0", "host_ref":"c", "host_api":"0.2.8"}) as formal:
            hosts = plan.hosts_for_record([self.stable, self.main], {"required_hosts": ["2.1.0"]}, include_claims=True)
        formal.assert_called_once_with("2.1.0")
        self.assertEqual([h["host_version"] for h in hosts], ["2.2.0", "2.3.0-dev", "2.1.0"])

    def test_claimed_dev_host_requires_current_main_not_a_historical_version(self):
        with self.assertRaisesRegex(ValueError, "current-main"):
            plan.hosts_for_record([self.stable], {"required_hosts": ["current-main"]}, include_claims=True)

    def test_stable_range_does_not_claim_development_main(self):
        rows = plan.plan_rows(self.wheel, {"requires_deerflow": ">=2.2.0"}, [self.stable, self.main])
        self.assertEqual([row["required"] for row in rows], [True, False])

    def test_main_with_formal_version_is_not_the_formal_target(self):
        main = {**self.stable, "suffix": " (main)", "current_main": True}
        rows = plan.plan_rows(self.wheel, {"required_hosts": ["2.2.0"]}, [self.stable, main])
        self.assertEqual([row["required"] for row in rows], [True, False])

    def test_fixed_development_claim_is_included_and_main_is_advisory(self):
        sha = "c" * 40
        pinned = {"host_version": "2.3.0-dev", "host_ref": sha, "host_api": "0.2.13"}
        with patch.object(plan, "development_host", return_value=pinned) as resolve:
            hosts = plan.hosts_for_record([self.stable, self.main], {"required_hosts": ["dev:" + sha]}, include_claims=True)
        resolve.assert_called_once_with(sha)
        rows = plan.plan_rows(self.wheel, {"required_hosts": ["dev:" + sha]}, hosts)
        self.assertEqual([(r["host_version"], r["required"]) for r in rows],
            [("2.2.0", False), ("2.3.0-dev", False), ("2.3.0-dev", True)])
        self.assertNotEqual(rows[1]["suffix"], rows[2]["suffix"])
        self.assertIn(sha, rows[2]["suffix"])

    def test_same_development_commit_is_deduplicated(self):
        sha = "c" * 40
        main = {**self.main, "host_ref": sha}
        with patch.object(plan, "development_host") as resolve:
            hosts = plan.hosts_for_record([self.stable, main], {"required_hosts": ["dev:" + sha]}, include_claims=True)
        resolve.assert_not_called()
        rows = plan.plan_rows(self.wheel, {"required_hosts": ["dev:" + sha]}, hosts)
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[1]["required"])

    def test_development_pin_must_be_in_upstream_main_history(self):
        sha = "c" * 40
        plan.development_host.cache_clear()
        with patch.object(plan, "fetch_json", return_value={"status": "diverged", "merge_base_commit": {"sha": "d"*40}}):
            with self.assertRaisesRegex(ValueError, "upstream main"):
                plan.development_host(sha)
        plan.development_host.cache_clear()
