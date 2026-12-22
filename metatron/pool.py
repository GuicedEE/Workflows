"""Launch one-job GuicedEE runners on Metatron when Actions jobs are queued."""
import concurrent.futures
import json
import msvcrt
import os
from pathlib import Path
import re
import socket
import subprocess
import time

ORG = "GuicedEE"
GROUP = 4
LABEL = "metatron-guiced-ci"
IMAGE = "ne1-metatron-runner:local"
LIMIT = 10
IDLE_SECONDS = 600
ROOT = Path(__file__).resolve().parent
DOCKER = ["docker", "--context", "desktop-linux"]


def api(path, payload=None):
    args = ["gh", "api", path]
    if payload is not None:
        args += ["--method", "POST", "--input", "-"]
    output = subprocess.run(args, input=json.dumps(payload) if payload is not None else None,
                            text=True, capture_output=True, check=True, timeout=60)
    return json.loads(output.stdout)


def queued(repo):
    count = 0
    for status in ("queued", "in_progress"):
        result = api(f"repos/{ORG}/{repo}/actions/runs?status={status}&per_page=100")
        for run in result["workflow_runs"]:
            jobs = api(f"repos/{ORG}/{repo}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
            count += sum(job["status"] == "queued" and LABEL in job["labels"] for job in jobs["jobs"])
    return count


def count_queued():
    repos = api(f"orgs/{ORG}/repos?per_page=100&type=all")
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        return sum(pool.map(queued, [r["name"] for r in repos if not r["archived"]]))


def start():
    name = f"guiced-ci-{os.urandom(8).hex()}"
    registration = api(f"orgs/{ORG}/actions/runners/generate-jitconfig", {
        "name": name, "runner_group_id": GROUP, "labels": [LABEL], "work_folder": "_work"
    })
    config = registration["encoded_jit_config"]
    if not re.fullmatch(r"[A-Za-z0-9+/=_-]+", config):
        raise ValueError("Unexpected runner configuration")
    args = DOCKER + ["run", "--rm", "-i", "--init", "--name", name,
                     "--user", "runner", "--pull=never", "--security-opt=no-new-privileges=true",
                     "--cap-drop=ALL", "--cpus=3", "--memory=3g", "--memory-swap=3g",
                     "--pids-limit=512", "--entrypoint", "/bin/bash", IMAGE, "-ec",
                     'IFS= read -r config; test -n "$config"; exec ./run.sh --jitconfig "$config"']
    process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, text=True)
    process.stdin.write(config + "\n")
    process.stdin.close()
    print("Started", name, flush=True)
    return process


def retire_idle(runner):
    name = runner["name"]
    if not name.startswith("guiced-ci-") or runner["busy"]:
        return
    # Stop the container only after GitHub accepts deregistration.
    subprocess.run(["gh", "api", "--method", "DELETE",
                    f"orgs/{ORG}/actions/runners/{runner['id']}"],
                   check=True, capture_output=True, timeout=60)
    subprocess.run(DOCKER + ["stop", "--time", "10", name],
                   capture_output=True, timeout=30)
    print("Retired idle runner", name, flush=True)


def main():
    if socket.gethostname().casefold() != "metatron" or os.environ.get("DOCKER_HOST"):
        raise RuntimeError("Expected local Metatron Docker")
    lock = (ROOT / "pool.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("Another GuicedEE pool controller is running", flush=True)
        return
    group = api(f"orgs/{ORG}/actions/runner-groups/{GROUP}")
    if group["name"] != LABEL or group["visibility"] != "all" or not group["allows_public_repositories"]:
        raise RuntimeError("Unexpected Guiced runner group")
    image = json.loads(subprocess.check_output(DOCKER + ["image", "inspect", IMAGE]))[0]
    if image["Config"]["User"] != "runner":
        raise RuntimeError("Unexpected runner image")
    children = []
    idle_since = {}
    while not (ROOT / "stop").exists():
        try:
            children = [child for child in children if child.poll() is None]
            active = api(f"orgs/{ORG}/actions/runner-groups/{GROUP}/runners?per_page=100")["runners"]
            containers = set(subprocess.check_output(
                DOCKER + ["ps", "--format", "{{.Names}}"], text=True, timeout=30).splitlines())
            for runner in active[:]:
                if (runner["name"].startswith("guiced-ci-") and runner["status"] == "offline"
                        and not runner["busy"] and runner["name"] not in containers):
                    retire_idle(runner)
                    active.remove(runner)
            busy = sum(r["busy"] for r in active)
            queued_jobs = count_queued()
            demand = min(LIMIT, queued_jobs + busy)
            for _ in range(max(0, demand - max(len(children), len(active)))):
                children.append(start())
            now = time.monotonic()
            for runner in active:
                name = runner["name"]
                if runner["busy"] or queued_jobs:
                    idle_since.pop(name, None)
                elif now - idle_since.setdefault(name, now) >= IDLE_SECONDS:
                    current = api(f"orgs/{ORG}/actions/runners/{runner['id']}")
                    if not current["busy"] and count_queued() == 0:
                        retire_idle(current)
                        idle_since.pop(name, None)
            print(f"queued capacity {demand}, active {len(active)}, children {len(children)}", flush=True)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            print("Pool check failed:", type(error).__name__, flush=True)
        time.sleep(120)


if __name__ == "__main__":
    main()
