import base64
import hashlib
from pathlib import Path, PurePosixPath
import tempfile
import unittest

from skill_admission import checked_path, materialize, parse_entry, skill_roots, summarize, validated_tree


class AdmissionTests(unittest.TestCase):
    def test_input_is_immutable_github_source(self):
        good = {"repository_url": "https://github.com/owner/repo", "distribution": {"type": "git", "ref": "a" * 40, "path": "skills"}}
        self.assertEqual(parse_entry(good), ("owner/repo", "a" * 40, PurePosixPath("skills")))
        for bad in ("main", "../a", "a" * 39):
            with self.assertRaises(ValueError):
                parse_entry({**good, "distribution": {**good["distribution"], "ref": bad}})
        for bad in ("/abs", "a/../x", "a\\x", "a:b", "a//b", "a/./b"):
            with self.assertRaises(ValueError):
                checked_path(bad)

    def test_discovers_each_skill_and_metadata(self):
        files = [{"path": p} for p in ["README.md", "a/SKILL.md", "a/scripts/x.py", "b/SKILL.md"]]
        self.assertEqual(skill_roots(files), ([PurePosixPath("a"), PurePosixPath("b")], ["README.md"]))
        self.assertEqual(skill_roots([{"path": "SKILL.md"}]), ([PurePosixPath(".")], []))
        for p in ("a/nested/SKILL.md", "orphan.py"):
            with self.assertRaises(ValueError):
                skill_roots(files + [{"path": p}])

    def test_rejects_truncated_or_symlink_tree(self):
        ref, tree = "a" * 40, "b" * 40
        def fake(truncated=False, mode="100644"):
            def fetch(repo, resource):
                if resource == f"git/commits/{ref}":
                    return {"sha": ref, "tree": {"sha": tree}}
                return {"truncated": truncated, "tree": [{"path": "SKILL.md", "mode": mode, "type": "blob", "size": 3, "sha": "c" * 40}]}
            return fetch
        self.assertEqual(len(validated_tree("o/r", ref, PurePosixPath("."), fake())), 1)
        for fetch in (fake(truncated=True), fake(mode="120000")):
            with self.assertRaises(ValueError):
                validated_tree("o/r", ref, PurePosixPath("."), fetch)

    def test_materialize_checks_blob_hash(self):
        data = b"test"
        sha = hashlib.sha1(b"blob 4\0" + data).hexdigest()
        file = {"path": "x/SKILL.md", "size": 4, "sha": sha, "mode": "100644"}
        for valid in (True, False):
            def fetch(repo, resource):
                return {"sha": sha, "encoding": "base64", "content": base64.b64encode(data if valid else b"oops").decode()}
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                if valid:
                    materialize("o/r", [file], root, fetch)
                    self.assertEqual((root / "x/SKILL.md").read_bytes(), data)
                else:
                    with self.assertRaises(ValueError):
                        materialize("o/r", [file], root, fetch)

    def test_summary_is_fail_closed_and_redacted(self):
        facts = {"schema_version": "deerflow.skill-review.facts.v1", "subject": {"package_digest": "a" * 64}, "completeness": {"package_enumerated": True, "text_content_complete": True, "truncated": False, "not_assessed": []}, "findings": [], "summary": {}, "reader_errors": [], "analyzer_errors": []}
        self.assertEqual(summarize(facts, "a")["status"], "passed")
        for severity, status in [("error", "blocked"), ("blocker", "blocked"), ("warning", "review"), ("info", "passed")]:
            f = {**facts, "findings": [{"severity": severity, "rule_id": "test", "evidence": "never expose raw evidence", "message": "secret"}]}
            row = summarize(f, "a")
            self.assertEqual(row["status"], status)
            self.assertNotIn("evidence", row["findings"][0])
            self.assertNotIn("message", row["findings"][0])
        self.assertEqual(summarize({**facts, "reader_errors": [{"code": "read_failed"}]}, "a")["status"], "incomplete")
        self.assertEqual(summarize({**facts, "analyzer_errors": [{"code": "scan_failed"}]}, "a")["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
