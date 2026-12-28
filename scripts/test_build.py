import io
import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler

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
        with patch.object(build, "fetch_json", return_value=manifest), patch.object(build, "extension_metadata", return_value={"latest_stable_release": None, "latest_verified_release": None}):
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
        for key in ("namespace", "icon", "latest_stable_release", "latest_verified_release"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "generated"):
                build.validate({key: "demo"}, "extensions")

    def test_duplicate_namespaces_report_both_repositories(self):
        with self.assertRaisesRegex(ValueError, "owner/demo and other/demo"):
            build.check_namespaces([{"id": owner + "/demo", "namespace": "demo"} for owner in ("owner", "other")])

    def test_no_manifest_keeps_existing_shape(self):
        entries = [{"kind": kind} for kind in ("extension", "skill_pack", "mcp")]
        with patch.object(build, "extension_metadata", return_value={"latest_stable_release": None, "latest_verified_release": None}):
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


class RegisteredReleaseTests(unittest.TestCase):
    def setUp(self):
        self.entry = {
            "distribution": {"package": "demo"},
            "compatibility": {
                "0.1.0": {"verified_hosts": [{"version": "2.3.0-dev", "ci_url": "https://example.com/ci"}]},
                "0.1.1": {"requires_deerflow": ">=2.2.0"},
                "0.1.2rc1": {"verified_hosts": [{"version": "2.2.0"}]},
            },
        }

    def release(self, version, *, yanked=False):
        return {"info": {"version": version, "requires_python": ">=3.12",
                         "requires_dist": ["deerflow-extension-api>=0.2.9"]},
                "urls": [{"packagetype": "bdist_wheel", "yanked": yanked}]}

    def test_registered_versions_are_only_release_candidates(self):
        with patch.object(build, "fetch_json", side_effect=[self.release("0.1.1"), self.release("0.1.0")]) as fetch:
            result = build.extension_metadata(self.entry)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [
            "https://pypi.org/pypi/demo/0.1.1/json", "https://pypi.org/pypi/demo/0.1.0/json",
        ])
        self.assertEqual(result["latest_stable_release"]["version"], "0.1.1")
        verified = result["latest_verified_release"]
        self.assertEqual(verified["version"], "0.1.0")
        self.assertEqual(verified["compatibility"], self.entry["compatibility"]["0.1.0"])
        self.assertEqual(verified["requires_extension_api"], ">=0.2.9")

    def test_no_verified_version_does_not_recommend_unverified_version(self):
        self.entry["compatibility"] = {"0.1.1": {"requires_deerflow": ">=2.2.0"}}
        with patch.object(build, "fetch_json", return_value=self.release("0.1.1")):
            result = build.extension_metadata(self.entry)
        self.assertEqual(result["latest_stable_release"]["version"], "0.1.1")
        self.assertIsNone(result["latest_verified_release"])

    def test_yanked_wheel_is_not_recommended(self):
        self.entry["compatibility"]["0.1.1"] = self.entry["compatibility"]["0.1.0"]
        with patch.object(build, "fetch_json", side_effect=[self.release("0.1.1", yanked=True), self.release("0.1.0")]):
            result = build.extension_metadata(self.entry)
        self.assertEqual(result["latest_stable_release"]["version"], "0.1.0")
        self.assertEqual(result["latest_verified_release"]["version"], "0.1.0")

    def test_missing_registered_wheel_is_not_recommended(self):
        self.entry["compatibility"]["0.1.1"] = self.entry["compatibility"]["0.1.0"]
        missing = HTTPError("https://pypi.org/pypi/demo/0.1.1/json", 404, "Not Found", {}, None)
        with patch.object(build, "fetch_json", side_effect=[missing, self.release("0.1.0")]):
            result = build.extension_metadata(self.entry)
        self.assertEqual(result["latest_stable_release"]["version"], "0.1.0")
        self.assertEqual(result["latest_verified_release"]["version"], "0.1.0")

    def test_versions_are_sorted_using_pep440_not_lexicographically(self):
        self.entry["compatibility"]["0.1.10"] = {}
        self.assertEqual(build.registered_versions(self.entry), ["0.1.10", "0.1.1", "0.1.0"])

    def test_empty_registration_does_not_query_pypi(self):
        self.entry["compatibility"] = {}
        with patch.object(build, "fetch_json") as fetch:
            result = build.extension_metadata(self.entry)
        fetch.assert_not_called()
        self.assertEqual(result, {"latest_stable_release": None, "latest_verified_release": None})


class FetchJsonTests(unittest.TestCase):
    def request(self, url, env, accept="application/json"):
        with patch.dict(build.os.environ, env, clear=True), patch.object(
            build, "urlopen", return_value=io.BytesIO(b'{"ok": true}')
        ) as fetch:
            self.assertEqual(build.fetch_json(url, accept), {"ok": True})
            return fetch.call_args.args[0]

    def test_github_api_uses_step_token(self):
        request = self.request(
            "https://api.github.com/repos/bytedance/deer-flow/releases/latest",
            {"GH_TOKEN": "test-token"},
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")

    def test_token_is_not_sent_to_other_hosts_or_http(self):
        for url in (
            "https://pypi.org/pypi/demo/json",
            "https://raw.githubusercontent.com/owner/demo/main/manifest.json",
            "https://api.github.com.example.org/",
            "https://api.github.com@example.org/",
            "http://api.github.com/repos/owner/demo",
        ):
            with self.subTest(url=url):
                request = self.request(url, {"GH_TOKEN": "test-token"})
                self.assertIsNone(request.get_header("Authorization"))

    def test_without_token_preserves_anonymous_requests(self):
        request = self.request("https://api.github.com/repos/owner/demo", {})
        self.assertIsNone(request.get_header("Authorization"))

    def test_redirect_does_not_forward_token(self):
        request = self.request(
            "https://api.github.com/repos/owner/demo", {"GH_TOKEN": "test-token"}
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        redirected = HTTPRedirectHandler().redirect_request(
            request, None, 302, "Found", {}, "https://example.org/"
        )
        self.assertIsNone(redirected.get_header("Authorization"))


class RequiredHostValidationTest(unittest.TestCase):
    def test_required_host_declarations_reject_ambiguous_or_duplicate_values(self):
        import copy
        entries = build.read_entries()
        entry = next(e for e in entries if e["kind"] == "extension")
        version = next(iter(entry["compatibility"]))
        for claims in ["current-main", ["2.3.0-dev"], ["main"], ["dev:abc"], ["2.2.0", "2.2.0"], [1]]:
            candidate = copy.deepcopy(entry)
            candidate["compatibility"][version]["required_hosts"] = claims
            with self.assertRaisesRegex(ValueError, "required_hosts"):
                build.validate(candidate, "extensions")
        candidate = copy.deepcopy(entry)
        candidate["compatibility"][version]["required_hosts"] = ["2.2.0", "current-main", "dev:"+"a"*40]
        build.validate(candidate, "extensions")

class MetadataRetryTests(unittest.TestCase):
    def test_pypi_handshake_timeout_then_success(self):
        url = "https://pypi.org/pypi/demo/0.1.0/json"
        with patch("time.sleep") as delay, patch.object(build, "urlopen", side_effect=[
            URLError(TimeoutError("TLS handshake timed out")), io.BytesIO(b'{"ok":true}')
        ]) as fetch:
            self.assertEqual(build.fetch_json(url), {"ok": True})
            self.assertEqual(fetch.call_count, 2)
            delay.assert_called_once()

    def test_503_retries_bounded_then_raises_and_404_never_retries(self):
        url = "https://pypi.org/pypi/demo/0.1.0/json"
        for code, count in [(503, 3), (404, 1), (401, 1)]:
            with self.subTest(code=code), patch("time.sleep"), patch.object(
                build, "urlopen", side_effect=HTTPError(url, code, "error", {}, None)
            ) as fetch:
                with self.assertRaises(HTTPError):
                    build.fetch_json(url)
                self.assertEqual(fetch.call_count, count)

    def test_raw_github_transient_failure_uses_contents_api_at_same_ref(self):
        import base64, json
        ref = "a"*40
        raw = f"https://raw.githubusercontent.com/bytedance/deer-flow/{ref}/backend/pyproject.toml"
        data = b'[project]\nversion="2.3.0-dev"\n'
        contents = io.BytesIO(json.dumps({"type":"file","encoding":"base64","content":base64.b64encode(data).decode()}).encode())
        with patch.dict(build.os.environ, {"GH_TOKEN":"test-token"}, clear=True), patch("time.sleep"), patch.object(
            build, "urlopen", side_effect=[HTTPError(raw,503,"unavailable",{},None)]*3 + [contents]
        ) as fetch:
            self.assertEqual(build.fetch_bytes(raw), data)
            self.assertEqual(fetch.call_count, 4)
            for call in fetch.call_args_list[:3]:
                self.assertEqual(call.args[0].full_url, raw)
                self.assertIsNone(call.args[0].get_header("Authorization"))
            request = fetch.call_args.args[0]
            self.assertEqual(request.full_url, f"https://api.github.com/repos/bytedance/deer-flow/contents/backend/pyproject.toml?ref={ref}")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-token")

    def test_missing_raw_file_does_not_fallback(self):
        raw = "https://raw.githubusercontent.com/owner/demo/main/deerflow-extension.json"
        with patch("time.sleep"), patch.object(build,"urlopen",side_effect=HTTPError(raw,404,"missing",{},None)) as fetch:
            with self.assertRaises(HTTPError):
                build.fetch_json(raw)
            self.assertEqual(fetch.call_count, 1)

    def test_rate_limit_respects_bounded_retry_after(self):
        url = "https://pypi.org/pypi/demo/0.1.0/json"
        with patch("time.sleep") as delay, patch.object(build, "urlopen", side_effect=[
            HTTPError(url, 429, "rate limited", {"Retry-After": "9"}, None), io.BytesIO(b'{"ok":true}')
        ]):
            self.assertEqual(build.fetch_json(url), {"ok": True})
            delay.assert_called_once_with(9)
        with patch("time.sleep") as delay, patch.object(build, "urlopen", side_effect=HTTPError(
            url, 429, "rate limited", {"Retry-After": "120"}, None
        )) as fetch, self.assertRaises(HTTPError):
            build.fetch_json(url)
        fetch.assert_called_once()
        delay.assert_not_called()

    def test_retry_backoff_matches_marketplace_build_policy(self):
        url = "https://pypi.org/pypi/demo/0.1.0/json"
        with patch("time.sleep") as delay, patch.object(build, "urlopen", side_effect=[
            URLError(TimeoutError("TLS handshake timed out")), HTTPError(url, 503, "unavailable", {}, None),
            io.BytesIO(b'{"ok":true}')
        ]) as fetch:
            self.assertEqual(build.fetch_json(url), {"ok": True})
        self.assertEqual(delay.call_args_list, [call(2), call(4)])
        self.assertEqual(fetch.call_count, 3)

    def test_raw_rate_limit_or_retry_after_does_not_fallback(self):
        raw = "https://raw.githubusercontent.com/owner/demo/main/deerflow-extension.json"
        for code, headers, attempts in [(429, {}, 3), (503, {"Retry-After": "31"}, 1),
                                       (503, {"Retry-After": "2"}, 3), (403, {}, 1)]:
            with self.subTest(code=code, headers=headers), patch("time.sleep"), patch.object(
                build, "urlopen", side_effect=[HTTPError(raw, code, "unavailable", headers, None)
                                             for _ in range(attempts)]
            ) as fetch, self.assertRaises(HTTPError):
                build.fetch_json(raw)
            self.assertEqual(fetch.call_count, attempts)
            self.assertTrue(all(c.args[0].full_url == raw for c in fetch.call_args_list))

    def test_invalid_json_is_not_retried(self):
        with patch("time.sleep") as delay, patch.object(build, "urlopen", return_value=io.BytesIO(b'invalid')) as fetch:
            with self.assertRaises(json.JSONDecodeError):
                build.fetch_json("https://pypi.org/pypi/demo/0.1.0/json")
        fetch.assert_called_once()
        delay.assert_not_called()

    def test_required_manifest_enrich_recovers_after_raw_outage(self):
        import base64
        raw = "https://raw.githubusercontent.com/owner/demo/main/deerflow-extension.json"
        api = "https://api.github.com/repos/owner/demo/contents/deerflow-extension.json?ref=main"
        manifest = {"id": "demo", "locales": {"en-US": {"title": "Demo", "description": "Example"}}}
        response = {"type": "file", "encoding": "base64", "content": base64.b64encode(json.dumps(manifest).encode()).decode()}
        entry = {"kind": "extension", "id": "owner/demo", "repository_url": "https://github.com/owner/demo",
                 "documentation": {"manifest_path": "deerflow-extension.json"}}
        with patch("time.sleep"), patch.object(build, "urlopen", side_effect=[
            *[HTTPError(raw, 503, "Backend.max_conn reached", {}, None) for _ in range(3)],
            io.BytesIO(json.dumps(response).encode())
        ]) as fetch, patch.object(build, "extension_metadata", return_value={"latest_stable_release": None, "latest_verified_release": None}):
            self.assertEqual(build.enrich(entry)["namespace"], "demo")
        self.assertEqual([c.args[0].full_url for c in fetch.call_args_list], [raw, raw, raw, api])

    def test_no_retry_for_certificate_verification_failure(self):
        import ssl
        error = URLError(ssl.SSLCertVerificationError("certificate verify failed"))
        with patch("time.sleep") as delay,patch.object(build,"urlopen",side_effect=error) as fetch:
            with self.assertRaises(URLError):
                build.fetch_json("https://pypi.org/pypi/demo/json")
            self.assertEqual(fetch.call_count,1)
            delay.assert_not_called()

    def test_raw_fallback_rejects_other_origins_and_ambiguous_refs(self):
        for url in ["https://raw.githubusercontent.com.example.org/owner/repo/main/file",
                    "https://raw.githubusercontent.com/owner/repo/feature/file",
                    "https://raw.githubusercontent.com/owner/repo/main/%2E%2E/other",
                    "https://raw.githubusercontent.com/owner/repo/main/file?ref=other"]:
            with self.subTest(url=url):
                self.assertIsNone(build.github_contents_url(url))
