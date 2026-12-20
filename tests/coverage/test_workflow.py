"""Run with python -B -m unittest discover -s tests/coverage -v (Maven, Java and PyYAML)."""

from contextlib import contextmanager, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

import yaml


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
spec = importlib.util.spec_from_file_location("receipt", REPO / "scripts/coverage/receipt.py")
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)
WORKFLOW = yaml.safe_load((REPO / ".github/workflows/projects.yml").read_text(encoding="utf-8"))
JOBS = WORKFLOW["jobs"]
STEPS = {step["id"]: step for step in JOBS["build"]["steps"] if "id" in step}
PROJECT = "fixture_project"
SECRET = "fixture-secret-do-not-print"
OTHER_REVISION = "0" * 40


@contextmanager
def temporary_directory(parent):
    directory = parent / ("fixture-" + uuid4().hex[:12])
    directory.mkdir()
    try:
        yield directory
    finally:
        shutil.rmtree(directory)


class WorkflowCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = cls.enterClassContext(temporary_directory(HERE))
        cls.revision = receipt.revision()
        settings = cls.root / "settings.xml"
        settings.write_text("<settings/>", encoding="utf-8")
        cls.builds = {}
        for base_dir in ("", "modules/nested module/"):
            checkout = cls.root / ("nested" if base_dir else "root")
            module = checkout / base_dir
            shutil.copytree(HERE / "fixtures/module", module)
            state = cls.root / ("nested-state" if base_dir else "root-state")
            state.mkdir()
            output = state / "output"
            with (patch.object(receipt.tempfile, "mkdtemp", return_value=str(state)),
                  patch.dict(os.environ, {"RUNNER_TEMP": str(cls.root), "GITHUB_OUTPUT": str(output)}),
                  patch.object(sys, "argv", shlex.split(STEPS["coverage_start"]["run"])[1:])):
                if receipt.main() or output.read_text(encoding="utf-8").strip() != f"state={state}":
                    raise AssertionError("Could not record coverage build provenance")
            # Expand the workflow's single Bash default-value expression on Windows as well.
            mvn = shlex.split(STEPS["verify"]["run"].replace(
                "$" + "{EFFECTIVE_BASE_DIR:-.}", base_dir or "."
            ))
            mvn[0] = shutil.which(mvn[0]) or mvn[0]
            build = subprocess.run(
                mvn + ["-ntp", "-s", str(settings), "-gs", str(settings),
                       "-Dmaven.repo.local=" + str(cls.root / "maven-repository")],
                cwd=checkout, capture_output=True, text=True, errors="replace", timeout=180,
            )
            if build.returncode:
                raise AssertionError(f"Maven verify failed for {base_dir or '.'}\n{build.stdout}\n{build.stderr}")
            cls.builds[base_dir] = (checkout, state / "build.json")

    def run_fixture(self, base_dir, local="valid", scan="imported", gate="OK", pr=False):
        checkout, provenance = self.builds[base_dir]
        started_ns = json.loads(provenance.read_text(encoding="utf-8"))["started_ns"]
        with temporary_directory(self.root) as root:
            work = root / "checkout"
            shutil.copytree(checkout, work)
            module = work / base_dir
            report = module / receipt.REPORT
            state = root / "state"
            state.mkdir()
            shutil.copyfile(provenance, state / "build.json")
            if local == "missing":
                report.rename(root / "unused.xml")
            elif local == "empty":
                report.write_bytes(b"")
            elif local == "stale":
                os.utime(report, ns=(started_ns - 1, started_ns - 1))
            elif local == "unmapped":
                report.write_bytes(report.read_bytes().replace(b'name="example', b'name="unknown'))
            elif local == "skipped":
                for xml in (module / "target/surefire-reports").glob("TEST-*.xml"):
                    xml.write_text('<testsuite tests="1" skipped="1" failures="0" errors="0"/>', encoding="utf-8")
            elif local == "zero":
                contents = report.read_text(encoding="utf-8")
                # Preserve the real JaCoCo file layout while zeroing all instruction hits.
                contents = re.sub(r'mi="(\d+)" ci="(\d+)"', lambda match:
                                  f'mi="{int(match[1]) + int(match[2])}" ci="0"', contents)
                report.write_text(contents, encoding="utf-8")

            scan_revision = OTHER_REVISION if scan == "wrong-scanner-revision" else self.revision
            log_path = module / "unexpected.xml" if scan == "wrong-path" else report
            log = [f"09:01:00.000 INFO {receipt.SENSOR}"]
            if scan == "no-import":
                log.append("09:01:00.100 INFO No report imported, no coverage information will be imported")
            elif scan != "failed":
                log.append(f"09:01:00.100 DEBUG Reading report '{log_path}'")
            if scan == "unmapped-by-scanner":
                log.append("09:01:00.150 WARN No coverage was imported from this report.")
            log += [f"09:01:00.200 INFO {receipt.SENSOR} (done) | time=200ms",
                    f"09:01:00.500 DEBUG SCM revision ID '{scan_revision}'",
                    f"09:01:01.000 DEBUG sonar.token={SECRET}"]

            server_revision = OTHER_REVISION if scan == "wrong-analysis-revision" else self.revision
            ce_completed = False

            def sonar(route, **params):
                nonlocal ce_completed
                if route == "ce/task":
                    self.assertEqual(params, {"id": "task-1"})
                    completed = ce_completed
                    ce_completed = True
                    status = "SUCCESS" if completed else "IN_PROGRESS"
                    return {"task": {"id": "task-1", "componentKey": PROJECT, "analysisId": "analysis-1",
                                     "status": "FAILED" if scan == "processing-failed" else status}}
                if route == "project_analyses/search":
                    self.assertEqual(params, {"project": PROJECT, "ps": 100, "branch": "master"})
                    return {"analyses": [{"key": "other-analysis", "revision": self.revision},
                                         {"key": "analysis-1", "revision": server_revision}]}
                if route == "project_pull_requests/list":
                    self.assertEqual(params, {"project": PROJECT})
                    return {"pullRequests": [{"key": "42", "commit": {"sha": server_revision}}]}
                if route == "qualitygates/project_status":
                    self.assertEqual(params, {"analysisId": "analysis-1"})
                    return {"projectStatus": {"status": gate, "conditions": [{"value": SECRET}]}}
                self.fail(f"Unexpected API route {route}")

            run = subprocess.run

            def scanner_run(args, **kwargs):
                if args[0] != "scanner-fixture":
                    return run(args, **kwargs)
                self.assertIn(f"-Dsonar.projectBaseDir={module}", args)
                self.assertIn("-Dsonar.coverage.jacoco.xmlReportPaths=target/site/jacoco/jacoco.xml", args)
                self.assertIn(f"-Dsonar.scm.revision={self.revision}", args)
                self.assertIn("-Dsonar.verbose=false", args)
                self.assertNotIn(SECRET, " ".join(args))
                if scan != "failed":
                    query = "pullRequest=42" if pr else "branch=master"
                    (state / "report-task.txt").write_text(
                        f"projectKey={PROJECT}\nceTaskId=task-1\n"
                        f"dashboardUrl=https://sonarcloud.io/dashboard?id={PROJECT}&{query}\n"
                        f"ceTaskUrl=https://example.invalid/{SECRET}\n", encoding="utf-8",
                    )
                return subprocess.CompletedProcess(args, int(scan == "failed"), "\n".join(log))

            stdout = io.StringIO()
            env = {
                "EFFECTIVE_BASE_DIR": base_dir, "COVERAGE_PROJECT": PROJECT, "COVERAGE_ORGANIZATION": "fixture",
                "PR_NUMBER": "42" if pr else "", "SONAR_TOKEN": SECRET, "GITHUB_TOKEN": SECRET,
                "GITHUB_STEP_SUMMARY": str(root / "summary"), "GITHUB_OUTPUT": str(root / "output"),
                "VERIFY_OUTCOME": "success", "COVERAGE_STATE": str(state),
                "SONARCLOUD_PAUSED": "true" if scan == "paused" else "false",
                "COVERAGE_AUTOMATIC": "true" if scan == "automatic" else "false",
            }
            cwd = Path.cwd()
            os.chdir(work)
            try:
                with (patch.dict(os.environ, env), patch.object(receipt, "install_scanner", return_value="scanner-fixture"),
                      patch.object(receipt.subprocess, "run", side_effect=scanner_run),
                      patch.object(receipt, "sonar", side_effect=sonar), patch.object(receipt.time, "sleep"),
                      redirect_stdout(stdout)):
                    outcome = "skipped" if scan in ("automatic", "paused") else "success"
                    if outcome != "skipped":
                        with patch.object(sys, "argv", shlex.split(STEPS["sonar_scan"]["run"])[1:]):
                            if receipt.main():
                                outcome = "failure"
                    if scan == "report-changed":
                        report.write_bytes(report.read_bytes() + b"\n")
                    os.environ["SCAN_OUTCOME"] = outcome
                    with patch.object(sys, "argv", ["receipt.py", "check"]):
                        status = receipt.main()
            finally:
                os.chdir(cwd)
            summary = (root / "summary").read_text(encoding="utf-8")
            self.assertNotIn(SECRET, stdout.getvalue())
            self.assertNotIn(SECRET, summary)
            self.assertNotIn("example.invalid", summary)
            doc = json.loads("\n".join(line[4:] for line in summary.splitlines()[2:]))
            output = root / "output"
            verified = "true" if output.exists() and "verified=true" in output.read_text(encoding="utf-8") else ""
            with patch.dict(os.environ, {"COVERAGE_VERIFIED": verified}), redirect_stdout(stdout):
                require = JOBS["coverage"]["steps"][0]["run"]
                if status:
                    with self.assertRaises(SystemExit) as error:
                        exec(require)
                    self.assertEqual(error.exception.code, 1)
                else:
                    exec(require)
            return status, doc

    def test_cloud_pause_preserves_local_checks(self):
        self.assertEqual(JOBS["build"]["env"]["SONARCLOUD_PAUSED"], "true")
        steps = {step.get("name"): step for step in JOBS["build"]["steps"]}
        for name in ("Cache SonarQube packages", "Verify automatic SonarCloud quality gate", "SonarCloud analyze"):
            self.assertIn("env.SONARCLOUD_PAUSED != 'true'", steps[name]["if"])
        self.assertIn("env.SONARCLOUD_PAUSED != 'true'", STEPS["coverage_receipt"]["env"]["SONAR_TOKEN"])
        with patch.object(receipt, "check_cloud", side_effect=AssertionError("unexpected cloud check")):
            for base in self.builds:
                status, doc = self.run_fixture(base, scan="paused")
                self.assertEqual((status, doc["import"], doc["quality_gate"]), (0, "paused", "unavailable"))
                for local in ("missing", "skipped", "stale"):
                    self.assertEqual(self.run_fixture(base, local=local, scan="paused")[0], 1)

    def test_root_and_nested_real_maven_receipts(self):
        for base_dir in self.builds:
            with self.subTest(base_dir=base_dir):
                status, doc = self.run_fixture(base_dir, pr=bool(base_dir))
                self.assertEqual(status, 0, doc)
                self.assertEqual(doc["project_key"], PROJECT)
                self.assertEqual(doc["revision"], self.revision)
                self.assertEqual(doc["analysis_revision"], self.revision)
                self.assertEqual(doc["xml_path"], base_dir + receipt.REPORT.as_posix())
                self.assertEqual(doc["test_counts"], dict(tests=1, failures=0, errors=0, skipped=0, executed=1))
                self.assertEqual((doc["mapped_classes"], doc["covered_lines"], doc["missed_lines"]), (1, 1, 1))
                self.assertEqual(doc["import"], "verified")
                print(json.dumps(doc, sort_keys=True))

    def test_negative_local_reports_at_both_depths(self):
        for base_dir in self.builds:
            for local, issue in (("missing", "XML is missing"), ("empty", "XML is empty"),
                                 ("stale", "XML is stale"), ("unmapped", "no lines mapped"),
                                 ("skipped", "No tests ran")):
                with self.subTest(base_dir=base_dir, local=local):
                    status, doc = self.run_fixture(base_dir, local=local)
                    self.assertEqual(status, 1)
                    self.assertIn(issue, " ".join(doc["failures"]))
                    self.assertNotIn("covered_lines", doc)

    def test_measured_zero_at_both_depths(self):
        for base_dir in self.builds:
            with self.subTest(base_dir=base_dir):
                status, doc = self.run_fixture(base_dir, local="zero")
                self.assertEqual(status, 0, doc)
                self.assertEqual((doc["mapped_classes"], doc["covered_lines"], doc["missed_lines"]), (1, 0, 2))

    def test_scanner_reports_at_both_depths(self):
        for base_dir in self.builds:
            for scan, issue in (
                ("no-import", "JaCoCo import is missing"),
                ("wrong-path", "JaCoCo import is missing"),
                ("unmapped-by-scanner", "JaCoCo import is missing"),
                ("wrong-scanner-revision", "scanner did not record the Maven verification revision"),
                ("wrong-analysis-revision", "SonarCloud analyzed a different revision"),
                ("processing-failed", "SonarCloud failed to process"),
                ("report-changed", "could not be matched to a fresh Maven report"),
                ("failed", "scanner submission metadata is missing"),
                ("automatic", "automatic analysis does not import"),
            ):
                with self.subTest(base_dir=base_dir, scan=scan):
                    status, doc = self.run_fixture(base_dir, scan=scan, pr=bool(base_dir))
                    self.assertEqual(status, 1)
                    self.assertIn(issue, " ".join(doc["failures"]))
                    self.assertEqual(doc["import"], "unverified")
            status, doc = self.run_fixture(base_dir, gate="ERROR")
            self.assertEqual(status, 0, doc)
            self.assertEqual((doc["import"], doc["quality_gate"]), ("verified", "ERROR"))
            status, doc = self.run_fixture(base_dir, scan="no-import", gate="ERROR")
            self.assertEqual(status, 1, doc)
            self.assertEqual((doc["import"], doc["quality_gate"]), ("unverified", "ERROR"))

    def test_snapshot_tolerance_does_not_leak_to_coverage_job(self):
        tolerance = STEPS["sonar_scan"]["continue-on-error"]
        for term in ("reportSnapshotSonar", "snapshotOnly", "refs/heads/master", "skipDeploy", "publishToCentral"):
            self.assertIn(term, tolerance)
        self.assertIs(STEPS["coverage_receipt"]["continue-on-error"], True)
        self.assertIn("steps.coverage_receipt.outputs.verified", JOBS["build"]["outputs"]["coverage_verified"])
        self.assertNotIn("continue-on-error", JOBS["coverage"]["steps"][0])
        self.assertEqual(JOBS["coverage"]["needs"], "build")
        status, doc = self.run_fixture("", scan="failed")
        self.assertEqual(status, 1)
        self.assertEqual(doc["scanner_outcome"], "failure")

    def test_pinned_scanner_launcher(self):
        with temporary_directory(self.root) as state:
            launcher = receipt.install_scanner(state)
            command = launcher.with_suffix(".bat") if os.name == "nt" else launcher
            result = subprocess.run([str(command), "--version"], cwd=state, capture_output=True,
                                    text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("SonarScanner CLI " + receipt.SCANNER_VERSION, result.stdout)


if __name__ == "__main__":
    unittest.main()
