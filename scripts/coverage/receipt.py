"""Collect a Maven coverage receipt and bind the JaCoCo import to a SonarCloud analysis."""

import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen
import xml.etree.ElementTree as ET
import zipfile


REPORT = Path("target/site/jacoco/jacoco.xml")
SCANNER_VERSION = "8.0.1.6346"  # Same CLI release as the previous scan action.
SCANNER_SHA256 = "8fbfb1eb546b734a60fc3e537108f06e389a8ca124fbab3a16236a8a51edcc15"
SONAR_HOST = "sonarcloud.io"
IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]+")
REVISION = re.compile(r"[a-f0-9]{40}")
SENSOR = "Sensor JaCoCo XML Report Importer [jacoco]"


class CoverageError(Exception):
    pass


def append_env_file(name, text):
    with Path(os.environ[name]).open("a", encoding="utf-8") as output:
        output.write(text + "\n")


def module_root():
    workspace = Path.cwd()
    module = (workspace / os.environ.get("EFFECTIVE_BASE_DIR", "")).resolve()
    if not module.is_relative_to(workspace):
        raise CoverageError("The module directory is outside the checkout.")
    return module


def revision():
    result = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    value = result.stdout.strip()
    if result.returncode or not REVISION.fullmatch(value):
        raise CoverageError("Could not identify the checked-out commit.")
    return value


def start():
    state = Path(tempfile.mkdtemp(prefix="coverage-", dir=os.environ["RUNNER_TEMP"]))
    (state / "build.json").write_text(json.dumps({
        "revision": revision(),
        "started_ns": time.time_ns(),
    }), encoding="utf-8")
    append_env_file("GITHUB_OUTPUT", f"state={state}")


def test_counts(module, started_ns):
    totals = dict.fromkeys(("tests", "failures", "errors", "skipped"), 0)
    for directory in ("surefire-reports", "failsafe-reports"):
        for path in (module / "target" / directory).glob("TEST-*.xml"):
            if path.stat().st_mtime_ns <= started_ns:
                continue
            root = ET.parse(path).getroot()
            suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
            for suite in suites:
                counts = {key: int(suite.get(key, "0")) for key in totals}
                if min(counts.values()) < 0 or counts["tests"] < sum(
                    counts[key] for key in ("failures", "errors", "skipped")
                ):
                    raise CoverageError("Invalid Maven test counts.")
                for key, count in counts.items():
                    totals[key] += count
    totals["executed"] = totals["tests"] - totals["skipped"]
    return totals


def jacoco_counts(module, started_ns):
    path = module / REPORT
    if not path.is_file():
        raise CoverageError("JaCoCo XML is missing.")
    stat = path.stat()
    if not stat.st_size:
        raise CoverageError("JaCoCo XML is empty.")
    if stat.st_mtime_ns <= started_ns:
        raise CoverageError("JaCoCo XML is stale. It predates Maven verify.")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    report = ET.parse(path).getroot()
    if report.tag != "report" or not report.findall(".//package/sourcefile/line"):
        raise CoverageError("JaCoCo XML contains no line measurements.")

    classes = set()
    lines = {}
    for package in report.iter("package"):
        package_name = package.attrib["name"]
        for source in package.findall("sourcefile"):
            source_name = source.attrib["name"]
            relative = Path(package_name) / source_name
            if relative.is_absolute() or ".." in relative.parts or not (
                module / "src/main/java" / relative
            ).is_file():
                continue
            mapped = {
                klass.attrib["name"] for klass in package.findall("class")
                if klass.get("sourcefilename") == source_name
                and klass.attrib["name"].rpartition("/")[0] == package_name
                and (module / "target/classes" / (klass.attrib["name"] + ".class")).is_file()
            }
            if not mapped:
                continue
            for line in source.findall("line"):
                number, covered, missed = (int(line.attrib[key]) for key in ("nr", "ci", "mi"))
                if number < 1 or min(covered, missed) < 0:
                    raise CoverageError("JaCoCo XML contains invalid line measurements.")
                if covered or missed:
                    key = (relative, number)
                    lines[key] = lines.get(key, False) or covered > 0
                    classes.update(mapped)
    if not lines:
        raise CoverageError("JaCoCo XML has no lines mapped to module sources and classes.")
    covered = sum(lines.values())
    return {
        "xml_sha256": digest, "mapped_classes": len(classes),
        "covered_lines": covered, "missed_lines": len(lines) - covered,
    }


def install_scanner(state):
    url = ("https://binaries.sonarsource.com/Distribution/sonar-scanner-cli/"
           f"sonar-scanner-cli-{SCANNER_VERSION}.zip")
    with urlopen(url, timeout=30) as response:
        archive = response.read()
    if hashlib.sha256(archive).hexdigest() != SCANNER_SHA256:
        raise CoverageError("SonarScanner CLI archive checksum mismatch.")
    with zipfile.ZipFile(io.BytesIO(archive)) as distribution:
        distribution.extractall(state)
    launcher = state / f"sonar-scanner-{SCANNER_VERSION}" / "bin" / "sonar-scanner"
    launcher.chmod(0o700)
    return launcher


def scanner_evidence(output, module):
    """Keep fixed facts from the raw debug stream. Never emit that stream."""
    inside = imported = read_expected = invalid = False
    revisions = set()
    report = (module / REPORT).resolve()
    for line in output.splitlines():
        if match := re.search(r"\bSCM revision ID ['\"]([a-f0-9]{40})['\"]", line):
            revisions.add(match[1])
        if line.rstrip().endswith(SENSOR):
            inside, read_expected, invalid = True, False, False
        elif inside and SENSOR + " (done)" in line:
            imported = imported or (read_expected and not invalid)
            inside = False
        elif inside:
            if match := re.search(r"\bReading report '(.+)'$", line.rstrip()):
                read_expected |= (module / match[1]).resolve() == report
            lowered = line.lower()
            invalid |= any(message in lowered for message in (
                "no report imported", "no coverage", "could not be read/imported",
                "cannot import coverage", "failed to import", "not found in the analysed sources",
                "could not be resolved unambiguously", "matched multiple project source files",
            ))
    return {"scanner_import": imported, "scanner_revision": next(iter(revisions)) if len(revisions) == 1 else None}


def scan(state, module):
    if not os.environ.get("SONAR_TOKEN"):
        raise CoverageError("The SonarCloud analysis token is unavailable.")
    head = revision()
    report_path = module / REPORT
    digest = hashlib.sha256(report_path.read_bytes()).hexdigest() if report_path.is_file() else None
    properties = {
        "host.url": f"https://{SONAR_HOST}",
        "projectKey": os.environ["COVERAGE_PROJECT"],
        "organization": os.environ["COVERAGE_ORGANIZATION"],
        "projectBaseDir": module,
        "language": "java",
        "sources": "src/main/java",
        "tests": "src/test/java",
        "java.binaries": "target/classes",
        "java.test.binaries": "target/test-classes",
        "java.libraries": "target/dependency/**/*.jar",
        "coverage.jacoco.xmlReportPaths": REPORT.as_posix(),
        "exclusions": "**/src/test/**,**/target/**",
        "test.exclusions": "**/src/test/**",
        "scm.revision": head,
        "scanner.metadataFilePath": state / "report-task.txt",
        "log.level": "DEBUG",
        "verbose": "false",
    }
    scanner = install_scanner(state)
    result = subprocess.run(
        [str(scanner), *(f"-Dsonar.{key}={value}" for key, value in properties.items())],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
    )
    evidence = scanner_evidence(result.stdout, module)
    evidence["scanner_xml_sha256"] = digest
    (state / "scanner.json").write_text(json.dumps(evidence), encoding="utf-8")
    print(f"SonarScanner exit status {result.returncode}. See the coverage receipt for import and processing results.")
    return result.returncode


def sonar(route, **params):
    headers = {}
    if token := os.environ.get("SONAR_TOKEN"):
        headers["Authorization"] = "Bearer " + token
    connection = http.client.HTTPSConnection(SONAR_HOST, timeout=15)
    try:
        connection.request("GET", f"/api/{route}?{urlencode(params)}", headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise CoverageError(f"SonarCloud {route} returned HTTP {response.status}.")
        return json.load(response)
    finally:
        connection.close()


def wait_for(fetch, deadline, error):
    while True:
        if result := fetch():
            return result
        if time.monotonic() >= deadline:
            raise CoverageError(error)
        time.sleep(min(5, max(0, deadline - time.monotonic())))


def processed_analysis(state, result, deadline):
    metadata = dict(
        line.split("=", 1) for line in (state / "report-task.txt").read_text(encoding="utf-8").splitlines()
        if "=" in line
    )
    project = result["project_key"]
    task_id = metadata.get("ceTaskId", "")
    if metadata.get("projectKey") != project or not IDENTIFIER.fullmatch(task_id):
        raise CoverageError("The scanner did not provide a task for the expected project.")

    def find_task():
        task = sonar("ce/task", id=task_id)["task"]
        if task.get("id") != task_id or task.get("componentKey") != project:
            raise CoverageError("SonarCloud returned a different processing task or project.")
        if task["status"] in {"PENDING", "IN_PROGRESS"}:
            return None
        if task["status"] != "SUCCESS":
            raise CoverageError("SonarCloud failed to process the scanner submission.")
        return task

    task = wait_for(find_task, deadline, "SonarCloud processing did not finish in time.")
    analysis = task.get("analysisId", "")
    if not IDENTIFIER.fullmatch(analysis):
        raise CoverageError("The processed scanner task has no analysis ID.")
    result.update(ce_task_id=task_id, analysis_id=analysis, processing="SUCCESS")
    query = parse_qs(urlsplit(metadata.get("dashboardUrl", "")).query)
    pr = os.environ.get("PR_NUMBER")
    if pr:
        if query.get("pullRequest") != [pr]:
            raise CoverageError("The processed analysis is for a different pull request.")

        def find_revision():
            rows = sonar("project_pull_requests/list", project=project)["pullRequests"]
            commit = next((row for row in rows if str(row["key"]) == pr), {}).get("commit")
            return commit.get("sha") if isinstance(commit, dict) else commit
    else:
        branch = query.get("branch", [None])[0]
        params = {"project": project, "ps": 100}
        if branch:
            params["branch"] = branch

        def find_revision():
            rows = sonar("project_analyses/search", **params)["analyses"]
            return next((row for row in rows if row["key"] == analysis), {}).get("revision")

    analyzed = wait_for(find_revision, deadline, "SonarCloud did not expose this analysis revision in time.")
    if analyzed != result["revision"]:
        raise CoverageError("SonarCloud analyzed a different revision from Maven verify.")
    result["analysis_revision"] = analyzed


def check_cloud(state, result, failures):
    try:
        if os.environ.get("COVERAGE_AUTOMATIC") == "true":
            raise CoverageError("SonarCloud automatic analysis does not import JaCoCo XML.")
        if not (state / "scanner.json").is_file():
            raise CoverageError("JaCoCo import is missing. The scanner did not produce evidence.")
        evidence = json.loads((state / "scanner.json").read_text(encoding="utf-8"))
        if not evidence["scanner_import"]:
            failures.append("JaCoCo import is missing. The scanner did not import the expected XML.")
        elif not result.get("xml_sha256") or evidence["scanner_xml_sha256"] != result["xml_sha256"]:
            failures.append("The imported XML could not be matched to a fresh Maven report.")
        if not (state / "report-task.txt").is_file():
            raise CoverageError("SonarCloud scanner submission metadata is missing.")
        if not result.get("revision") or evidence["scanner_revision"] != result["revision"]:
            raise CoverageError("The scanner did not record the Maven verification revision.")
        processed_analysis(state, result, time.monotonic() + 180)
        if not failures:
            result["import"] = "verified"
    except CoverageError as error:
        failures.append(str(error))
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        failures.append("SonarCloud analysis evidence is unreadable or unavailable.")

    if "analysis_id" in result:
        try:
            gate = sonar("qualitygates/project_status", analysisId=result["analysis_id"])["projectStatus"]["status"]
            if gate in {"OK", "ERROR", "WARN", "NONE"}:
                result["quality_gate"] = gate
        except (CoverageError, OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            # Gate lookup is informational for CI scanner runs, as before.
            pass


def check(state, module):
    project = os.environ["COVERAGE_PROJECT"]
    result = {
        "project_key": project, "xml_path": (module / REPORT).relative_to(Path.cwd()).as_posix(),
        "verify_outcome": os.environ["VERIFY_OUTCOME"], "scanner_outcome": os.environ["SCAN_OUTCOME"],
        "import": "unverified", "quality_gate": "unavailable",
    }
    failures = []
    try:
        build = json.loads((state / "build.json").read_text(encoding="utf-8"))
        result["revision"] = build["revision"]
        if result["verify_outcome"] != "success" or revision() != build["revision"]:
            raise CoverageError("Maven verification did not succeed on the recorded revision.")
        result["test_counts"] = test_counts(module, build["started_ns"])
        if not result["test_counts"]["executed"]:
            raise CoverageError("No tests ran. Maven test results are missing, stale or all skipped.")
        result.update(jacoco_counts(module, build["started_ns"]))
    except CoverageError as error:
        failures.append(str(error))
    except (OSError, ET.ParseError, ValueError, KeyError):
        failures.append("Maven coverage evidence is unreadable or invalid.")

    if os.environ.get("SONARCLOUD_PAUSED") == "true":
        result["import"] = "paused"
    else:
        check_cloud(state, result, failures)

    result["status"] = "failed" if failures else "verified"
    result["failures"] = failures
    receipt = json.dumps(result, indent=2, sort_keys=True)
    for variable in ("SONAR_TOKEN", "GITHUB_TOKEN"):
        if token := os.environ.get(variable):
            receipt = receipt.replace(token, "***")
    print(receipt)
    append_env_file("GITHUB_STEP_SUMMARY", "### Coverage receipt\n\n" + "\n".join(
        "    " + line for line in receipt.splitlines()
    ))
    if failures:
        print("::error::Coverage reporting failed. See the coverage receipt.")
        return 1
    append_env_file("GITHUB_OUTPUT", "verified=true")
    return 0


def main():
    command = sys.argv[1]
    try:
        if command == "start":
            start()
            return 0
        if not (state_directory := os.environ.get("COVERAGE_STATE")):
            raise CoverageError("Coverage build provenance is missing.")
        operation = {"scan": scan, "check": check}[command]
        return operation(Path(state_directory), module_root())
    except CoverageError as error:
        print(f"::error::{error}")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        print("::error::Coverage reporting could not read or write its evidence.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
