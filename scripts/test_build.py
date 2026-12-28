import io
import json
import ssl
from contextlib import redirect_stderr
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


    def test_manifest_enrichment_recovers_from_github_raw_503(self):
        url = "https://raw.githubusercontent.com/owner/demo/main/manifest.json"
        entry = {"kind": "extension", "id": "owner/demo",
                 "repository_url": "https://github.com/owner/demo",
                 "documentation": {"manifest_path": "manifest.json"}}
        manifest = {"id": "demo", "locales": {"en-US": {"title": "Demo", "description": "Example"}}}
        error = HTTPError(url, 503, "Backend.max_conn reached", {}, None)
        with patch.object(build, "urlopen", side_effect=[error, io.BytesIO(json.dumps(manifest).encode())]) as fetch, \
                patch("time.sleep") as sleep, patch.object(build, "extension_metadata", return_value=None), \
                patch.dict(build.os.environ, {"GH_TOKEN": "test-token"}), redirect_stderr(io.StringIO()) as stderr:
            result = build.enrich(entry)
        self.assertEqual(result["namespace"], "demo")
        self.assertEqual(result["name"], "Demo")
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(all(c.args[0].get_header("Authorization") is None for c in fetch.call_args_list))
        sleep.assert_called_once_with(2)
        self.assertIn("503", stderr.getvalue())

    def test_pypi_index_recovers_from_timeout_then_http_error(self):
        url = "https://pypi.org/simple/demo/"
        accept = "application/vnd.pypi.simple.v1+json"
        with patch.object(build, "urlopen", side_effect=[URLError(TimeoutError("TLS handshake timed out")),
                HTTPError(url, 502, "unavailable", {}, None), io.BytesIO(b'{"files": []}')]) as fetch, \
                patch("time.sleep") as sleep, redirect_stderr(io.StringIO()):
            self.assertEqual(build.fetch_json(url, accept), {"files": []})
        self.assertEqual(sleep.call_args_list, [call(2), call(4)])
        self.assertTrue(all(c.args[0].get_header("Accept") == accept and c.kwargs["timeout"] == 25
                            for c in fetch.call_args_list))

    def test_retry_after_is_respected_but_bounded(self):
        url = "https://api.github.com/repos/owner/demo"
        with patch.object(build, "urlopen", side_effect=[HTTPError(url, 429, "slow down", {"Retry-After": "9"}, None),
                io.BytesIO(b'{"ok": true}')]) as fetch, patch("time.sleep") as sleep, \
                patch.dict(build.os.environ, {"GH_TOKEN": "test-token"}), redirect_stderr(io.StringIO()):
            self.assertEqual(build.fetch_json(url), {"ok": True})
        sleep.assert_called_once_with(9)
        self.assertTrue(all(c.args[0].get_header("Authorization") == "Bearer test-token" for c in fetch.call_args_list))
        with patch.object(build, "urlopen", side_effect=HTTPError(url, 503, "wait", {"Retry-After": "31"}, None)) as fetch, \
                patch("time.sleep") as sleep, self.assertRaises(HTTPError):
            build.fetch_json(url)
        fetch.assert_called_once()
        sleep.assert_not_called()

    def test_retry_exhaustion_still_fails(self):
        url = "https://raw.githubusercontent.com/owner/demo/main/manifest.json"
        failures = [HTTPError(url, 503, "unavailable", {}, None) for _ in range(3)]
        with patch.object(build, "urlopen", side_effect=failures) as fetch, patch("time.sleep") as sleep, \
                redirect_stderr(io.StringIO()), self.assertRaises(HTTPError) as caught:
            build.fetch_json(url)
        self.assertEqual(caught.exception.code, 503)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(2), call(4)])

    def test_permanent_http_and_certificate_errors_are_not_retried(self):
        url = "https://pypi.org/pypi/demo/json"
        for error in (HTTPError(url, 404, "not found", {}, None), HTTPError(url, 403, "forbidden", {}, None),
                      URLError(ssl.SSLCertVerificationError("bad certificate"))):
            with self.subTest(error=error), patch.object(build, "urlopen", side_effect=error) as fetch, \
                    patch("time.sleep") as sleep, self.assertRaises(type(error)):
                build.fetch_json(url)
            fetch.assert_called_once()
            sleep.assert_not_called()

    def test_invalid_json_is_not_retried(self):
        with patch.object(build, "urlopen", return_value=io.BytesIO(b'invalid')) as fetch, \
                patch("time.sleep") as sleep, self.assertRaises(json.JSONDecodeError):
            build.fetch_json("https://pypi.org/pypi/demo/json")
        fetch.assert_called_once()
        sleep.assert_not_called()


    def test_manifest_falls_back_to_same_github_contents_after_persistent_503(self):
        raw = "https://raw.githubusercontent.com/owner/demo/main/nested/manifest.json"
        api = "https://api.github.com/repos/owner/demo/contents/nested/manifest.json?ref=main"
        manifest = {"id": "demo", "locales": {"en-US": {"title": "Demo", "description": "Example"}}}
        entry = {"kind": "extension", "id": "owner/demo",
                 "repository_url": "https://github.com/owner/demo",
                 "documentation": {"manifest_path": "nested/manifest.json"}}
        failures = [HTTPError(raw, 503, "Backend.max_conn reached", {}, None) for _ in range(3)]
        with patch.object(build, "urlopen", side_effect=[*failures, io.BytesIO(json.dumps(manifest).encode())]) as fetch, \
                patch("time.sleep") as sleep, patch.object(build, "extension_metadata", return_value=None), \
                patch.dict(build.os.environ, {"GH_TOKEN": "test-token"}), redirect_stderr(io.StringIO()):
            self.assertEqual(build.enrich(entry)["namespace"], "demo")
        requests = [item.args[0] for item in fetch.call_args_list]
        self.assertEqual([req.full_url for req in requests], [raw, raw, raw, api])
        self.assertEqual(requests[-1].get_header("Accept"), "application/vnd.github.raw+json")
        self.assertTrue(all(req.get_header("Authorization") is None for req in requests[:-1]))
        self.assertEqual(requests[-1].get_header("Authorization"), "Bearer test-token")
        self.assertEqual(sleep.call_args_list, [call(2), call(4)])

    def test_manifest_does_not_fallback_for_permanent_or_rate_limit_errors(self):
        raw = "https://raw.githubusercontent.com/owner/demo/main/manifest.json"
        for code, headers, expected_calls in ((404, {}, 1), (403, {}, 1), (429, {}, 3),
                                              (503, {"Retry-After": "60"}, 1)):
            with self.subTest(code=code, headers=headers), patch.object(build, "urlopen", side_effect=[
                HTTPError(raw, code, "failure", headers, None) for _ in range(expected_calls)]) as fetch, \
                    patch("time.sleep"), redirect_stderr(io.StringIO()), self.assertRaises(HTTPError):
                build.enrich({"kind": "extension", "id": "owner/demo",
                              "documentation": {"manifest_path": "manifest.json"}})
            self.assertEqual(fetch.call_count, expected_calls)
            self.assertTrue(all(c.args[0].full_url == raw for c in fetch.call_args_list))
