from datetime import date
import unittest
import io
from urllib.error import HTTPError

import publish_insights as insights


class InsightsTests(unittest.TestCase):
    def entry(self, package, kind="extension"):
        return {"kind": kind, "distribution": {"type": "pypi", "package": package},
                "name": "Test", "latest_stable_release": {"version": "1.0.0"}}

    def rows(self, package, *pairs):
        return {"package": package, "data": [
            {"category": "without_mirrors", "date": day, "downloads": count}
            for day, count in pairs
        ]}

    def test_only_main_workflow_builds_refresh_automatically(self):
        self.assertTrue(insights.should_publish({"GITHUB_ACTIONS": "true", "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "schedule"}))
        self.assertTrue(insights.should_publish({"GITHUB_ACTIONS": "true", "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "push"}))
        self.assertFalse(insights.should_publish({"GITHUB_ACTIONS": "true", "GITHUB_REF": "refs/pull/21/merge", "GITHUB_EVENT_NAME": "pull_request"}))
        self.assertFalse(insights.should_publish({"GITHUB_ACTIONS": "true", "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "pull_request"}))
        self.assertFalse(insights.should_publish({}))

    def test_collect_uses_only_catalog_pypi_extensions_without_duplicates(self):
        entries = [self.entry("deerflow-extension-demo"),
                   self.entry("deerflow-extension-demo"),
                   self.entry("other-extension-package"),
                   self.entry("ignored-skill", "skill_pack"),
                   self.entry("ignored-mcp", "mcp"),
                   {"kind": "extension", "distribution": {"type": "git"}}]
        called = []
        def fetch(p):
            called.append(p)
            return self.rows(p, ("2026-12-21", 3))
        data = insights.collect(entries, fetch, today=date(2026, 12, 22), pause=lambda: None)
        by_name = {p["package"]: p for p in data["packages"]}
        self.assertEqual(set(by_name), {"deerflow-extension-demo", "other-extension-package"})
        self.assertEqual(called, ["deerflow-extension-demo", "other-extension-package"])
        self.assertEqual(by_name["deerflow-extension-demo"]["version"], "1.0.0")
        self.assertEqual(data["as_of"], "2026-12-21")

    def test_catalog_additions_and_removals_take_effect_on_each_build(self):
        calls = []
        def fetch(p):
            calls.append(p)
            return self.rows(p, ("2026-12-21", 1))
        first = insights.collect([self.entry("old-package")], fetch, today=date(2026, 12, 22), pause=lambda: None)
        second = insights.collect([self.entry("new-package")], fetch, today=date(2026, 12, 22), pause=lambda: None)
        self.assertEqual([p["package"] for p in first["packages"]], ["old-package"])
        self.assertEqual([p["package"] for p in second["packages"]], ["new-package"])
        self.assertEqual(calls, ["old-package", "new-package"])

    def test_empty_catalog_does_not_query_pypi(self):
        def fetch(p):
            self.fail(f"Unexpected fetch for {p}")
        data = insights.collect([], fetch, today=date(2026, 12, 22), pause=lambda: None)
        self.assertEqual(data["packages"], [])
        self.assertIsNone(data["as_of"])

    def test_failed_and_empty_data_are_not_zero(self):
        def fetch(p):
            if p.endswith("demo"):
                raise HTTPError("https://pypistats.org/", 503, "service unavailable", {}, io.BytesIO())
            if p.endswith("anysearch"):
                return self.rows(p)
            return self.rows(p, ("2026-12-20", 4))
        data = insights.collect([self.entry("deerflow-extension-demo"), self.entry("deerflow-extension-anysearch"), self.entry("another-package")], fetch,
                                today=date(2026, 12, 22), pause=lambda: None)
        by_name = {p["package"]: p for p in data["packages"]}
        self.assertEqual(by_name["deerflow-extension-demo"]["status"], "unavailable")
        self.assertEqual(by_name["deerflow-extension-anysearch"]["status"], "no_data")
        self.assertNotIn("daily", by_name["deerflow-extension-demo"])
        self.assertEqual(data["as_of"], "2026-12-20")

    def test_rate_limit_stops_further_requests(self):
        called = []
        def fetch(p):
            called.append(p)
            raise HTTPError("https://pypistats.org/", 429, "rate limited", {}, io.BytesIO())
        data = insights.collect([self.entry("demo"), self.entry("second")], fetch, today=date(2026, 12, 22), pause=lambda: None)
        self.assertEqual(len(called), 1)
        self.assertTrue(all(p["status"] == "unavailable" for p in data["packages"]))

    def test_normalize_bounds_and_mirrors(self):
        payload = self.rows("demo", ("2026-06-01", 1), ("2026-12-20", 4),
                            ("2026-12-22", 200))
        payload["data"].append({"category": "with_mirrors", "date": "2026-12-21", "downloads": 999})
        self.assertEqual(insights.normalize(payload, "demo", date(2026, 12, 22)), {"2026-12-20": 4})

    def test_bad_api_data_is_rejected(self):
        for value in (-1, 3.5, True, "3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                insights.normalize(self.rows("demo", ("2026-12-21", value)), "demo", date(2026, 12, 22))
        with self.assertRaises(ValueError):
            insights.normalize(self.rows("wrong", ("2026-12-21", 3)), "demo", date(2026, 12, 22))
        with self.assertRaises(ValueError):
            insights.normalize(self.rows("demo", ("2026-12-21", 3), ("2026-12-21", 4)),
                               "demo", date(2026, 12, 22))

    def test_all_failed_has_no_observed_date(self):
        def fetch(p):
            raise TimeoutError()
        data = insights.collect([self.entry("demo")], fetch, today=date(2026, 12, 22), pause=lambda: None)
        self.assertIsNone(data["as_of"])
        self.assertTrue(all(p["status"] == "unavailable" for p in data["packages"]))
