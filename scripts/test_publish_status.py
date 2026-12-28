import io
import json
import unittest
from unittest.mock import patch
import zipfile

from publish_status import latest_report, read_report


def archive(run_id=1, **extra):
    rows = [{"host_ref": host, "package": "demo", "status": "failed"} for host in ("a", "b")]
    report = dict(schema_version=1, run_id=run_id, run_attempt=1, results=rows, **extra)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as output:
        output.writestr("compat-status.json", json.dumps(report))
    return data.getvalue()


class PublishStatusTests(unittest.TestCase):
    def test_legacy_reports_require_full_coverage(self):
        run = {"id": 1, "run_attempt": 1}
        self.assertIsNone(read_report(archive(), run, {"demo", "another"}))
        self.assertEqual(read_report(archive(), run, {"demo"})["run_id"], 1)

    def test_wrong_attempt_rejected(self):
        with self.assertRaises(ValueError):
            read_report(archive(), {"id": 1, "run_attempt": 2}, {"demo"})

    @patch("publish_status.api")
    def test_ignore_pr_and_targeted_runs_but_publish_failing_full_run(self, api):
        runs = [
            dict(id=3, event="pull_request", conclusion="success"),
            dict(id=2, event="workflow_dispatch", conclusion="success", run_attempt=1),
            dict(id=1, event="schedule", conclusion="failure", run_attempt=1),
        ]
        artifacts = json.dumps({"artifacts": [{"id": 42, "name": "compat-status-1", "expired": False}]})
        api.side_effect = [json.dumps({"workflow_runs": runs}), artifacts, archive(2, full_run=False),
                           artifacts, archive(1, full_run=True)]
        self.assertEqual(latest_report({"demo"})["run_id"], 1)

    def test_not_applicable_report_is_publishable_without_counting_as_success(self):
        payload = archive(full_run=True)
        with zipfile.ZipFile(io.BytesIO(payload)) as source:
            report = json.loads(source.read("compat-status.json"))
        report["results"][0]["status"] = "not_applicable"
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as output:
            output.writestr("compat-status.json", json.dumps(report))
        actual = read_report(data.getvalue(), {"id": 1, "run_attempt": 1}, {"demo"})
        self.assertEqual(actual["results"][0]["status"], "not_applicable")
