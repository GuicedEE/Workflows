# Scenario for GuicedEE/Workflows#2

- Issue: https://github.com/GuicedEE/Workflows/issues/2
- Author: Codex, scenario author
- Base revision: 76080394432a9410a9bb358b2a6c5f20f80ca201
- Issue body read: 2026-12-15 05:18:42 UTC

| # | Acceptance item (verbatim) | Command or inspection | Success observation | Negative observation |
| --- | --- | --- | --- | --- |
| S1 | Exercise root and nested modules. Record revision, project key, test counts, XML path, mapped classes and covered and missed lines. | Inspect `.github/workflows/projects.yml`, the focused workflow tests added by the implementation, and the issue evidence. Trace a root module and a module under a nonempty `baseDir` through verify and scanner processing. | Both cases actually run and their receipts identify the analyzed revision, project key, test counts, effective `target/site/jacoco/jacoco.xml` path, mapped classes and covered and missed lines. The nested path resolves under its module root. | A missing field, an unexercised case, a wrong revision or module path, or a receipt unsupported by test output fails this inspection. |
| S2 | Detect missing, empty, stale and unmapped reports, skipped tests and absent scanner import. Test negative fixtures and distinguish measured zero from missing data. | Inspect the focused workflow tests and their recorded execution results. For each root and nested case, trace the fixture setup, workflow invocation and asserted result. | Executed negative cases independently cover missing, empty, stale and unmapped XML, skipped tests and absent scanner import; each produces a reporting failure. A valid mapped report with zero covered lines is recorded as measured zero, not missing. | Any negative fixture accepted as a valid receipt, or measured zero conflated with absent data, fails the inspection. |
| S3 | Check scanner processing and analysis revision. Report missing import separately from a failed quality gate and expose it as a failed coverage check even when snapshots tolerate scanner errors. Redact credentials. | Inspect `.github/workflows/projects.yml`, focused tests and their execution results for scanner processing, revision, snapshot tolerance, check conclusion, quality gate and redaction. | Tests demonstrate matching revision and actual import; separately exercise missing import, wrong revision, failed quality gate, and a tolerated scanner failure in snapshot mode. Missing import yields a failed coverage check distinct from quality gate failure; logs and evidence contain no credentials. | Scanner exit success alone, a successful coverage check after missing import, treating a gate failure as missing import, a mismatched revision, or exposed credentials fails the inspection. |
| S4 | Run all applicable tests. Record commands, revisions, actual results and limitations on this issue. Distinguish local evidence from live CI and SonarCloud. | Inspect the issue evidence and focused test output along with `.github/workflows/projects.yml`. | Evidence names executable commands, tested revisions and actual results for all applicable tests, their limitations, and separately identifies local, live CI and SonarCloud observations. | Missing results, fabricated live evidence, or treating unrun tests as passing fails the inspection. |

## Fixtures

None. The inspections require focused tests and their execution evidence from the implementation; the scenario does not prescribe implementation-owned filenames.

## Result at the base revision

At `76080394432a9410a9bb358b2a6c5f20f80ca201`, from the repository root, ran:

```powershell
rg -n -i 'jacoco|coverage|surefire|revision|sonar_scan|quality.gate|report snapshot' .github/workflows/projects.yml
rg --files --hidden -g '!.git/**' -g '!keys/**' -g '!**/keys/**' -g '*test*' -g '*Test*'
```

The first command found `mvn ... -Pcoverage` at line 223 and the scanner XML path at line 286, revision matching only in the automatic quality gate block, and a warning for snapshot scanner failure. The second returned no test files. The issue comments contained no test evidence. S1–S4 fail: there are no demonstrated receipts, negative fixture results, scanner import checks or applicable test results. These are inspection results, not execution of a Maven module or a SonarCloud analysis.

## Gaps

This scenario is an inspection checklist, not an independent executable fixture harness. It cannot itself exercise root or nested Maven builds, generate negative reports, simulate scanner processing or prove a failed GitHub coverage check; those results must be demonstrated by the implementer's focused tests and independently reviewed. Live CI and SonarCloud results require authorized service runs and are not established at the base revision. The issue evidence must be posted by the executor. The repository's stated `AGENTS.md` was absent at the base revision.
