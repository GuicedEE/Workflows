import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("pool", Path(__file__).with_name("pool.py"))
pool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pool)


class PoolTest(unittest.TestCase):
    def test_demand_counts_queued_jobs_from_running_workflows(self):
        def api(path):
            if "/jobs?" in path:
                return {"jobs": [
                    {"status": "queued", "labels": [pool.LABEL]},
                    {"status": "completed", "labels": [pool.LABEL]},
                    {"status": "queued", "labels": ["ubuntu-latest"]},
                ]}
            return {"workflow_runs": [{"id": 1}] if "in_progress" in path else []}

        with patch.object(pool, "api", side_effect=api):
            self.assertEqual(pool.queued("Workflows"), 1)

    def test_demand_excludes_public_repositories_even_if_misconfigured(self):
        repos = {"repositories": [
            {"name": "private", "private": True, "archived": False},
            {"name": "public", "private": False, "archived": False},
        ]}
        with patch.object(pool, "api", return_value=repos), patch.object(pool, "queued", return_value=1) as queued:
            self.assertEqual(pool.count_queued(), 1)
            queued.assert_called_once_with("private")

    def test_idle_retirement_never_stops_busy_or_other_runner(self):
        with patch.object(pool.subprocess, "run") as run:
            pool.retire_idle({"name": "guiced-ci-one", "busy": True})
            pool.retire_idle({"name": "other-runner", "busy": False})
            run.assert_not_called()

    def test_failed_deregistration_keeps_container(self):
        with patch.object(pool.subprocess, "run", side_effect=pool.subprocess.CalledProcessError(1, "gh")) as run:
            with self.assertRaises(pool.subprocess.CalledProcessError):
                pool.retire_idle({"id": 1, "name": "guiced-ci-one", "busy": False})
            self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
