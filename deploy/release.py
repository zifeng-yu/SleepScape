#!/usr/bin/env python3
"""Deploy a GitHub main commit on the SleepScape Linux host."""

import argparse
import ctypes
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

APP = Path("/opt/sleepscape")
TOOLS = Path("/opt/sleepscape-tools")
ENVIRONMENTS = TOOLS / "releases"
ORIGIN = "https://github.com/zifeng-yu/SleepScape.git"
UV = TOOLS / "uv/bin/uv"
PYTHON = TOOLS / "python/cpython-3.12.10-linux-x86_64-gnu/bin/python3.12"
INDEX = "https://mirrors.aliyun.com/pypi/simple"
WEB = "sleepscape.service"
JOBS = ("garmin-sync", "maintenance")
PRIVATE = {".env", ".secrets", "data", "logs", ".venv"}
SHA = re.compile("[0-9a-f]{40}")


def run(*args, cwd=None, capture=False):
    return subprocess.run(
        args,
        cwd=APP if cwd is None else cwd,
        check=True,
        stdout=subprocess.PIPE if capture else None,
        text=True,
    ).stdout


def git(*args, cwd=None):
    return run("git", *args, cwd=cwd, capture=True).strip()


def check_tree(tree, revision):
    if not SHA.fullmatch(revision):
        raise ValueError("Expected a full Git commit ID")
    entries = git("ls-tree", "-z", revision, cwd=tree).split("\0")
    for entry in filter(None, entries):
        name = entry.split("\t", 1)[1]
        if name in PRIVATE or (name.startswith(".env.") and name != ".env.example"):
            raise ValueError(f"Reserved runtime path in commit: {name}")


def adopt(revision):
    """Attach repository metadata only after existing tracked files match the baseline."""
    if (APP / ".git").exists():
        return
    if not revision or not SHA.fullmatch(revision):
        raise ValueError("First deployment requires --adopt-current <existing full commit>")
    with tempfile.TemporaryDirectory(dir=APP) as tmp:
        tree = Path(tmp) / "source"
        run(
            "git",
            "clone",
            "--quiet",
            "--no-checkout",
            "--single-branch",
            "-b",
            "main",
            ORIGIN,
            tree,
        )
        git("merge-base", "--is-ancestor", revision, "origin/main", cwd=tree)
        check_tree(tree, revision)
        git("update-ref", "--no-deref", "HEAD", revision, cwd=tree)
        git("read-tree", revision, cwd=tree)
        metadata = tree / ".git"
        git("--git-dir", str(metadata), "--work-tree", str(APP), "diff", "--quiet", "HEAD", "--")
        metadata.chmod(0o700)
        metadata.rename(APP / ".git")


def preflight(env):
    run(
        "runuser",
        "-u",
        "sleepscape",
        "--",
        "env",
        "PYTHONDONTWRITEBYTECODE=1",
        env / "bin/python",
        "-c",
        "import os; os.umask(0o077); from sleepscape.app import create_app; "
        "from sleepscape.cli import main; create_app()",
    )


def prepare(revision):
    env = ENVIRONMENTS / revision
    if env.exists():
        preflight(env)
        return env
    env.mkdir()
    try:
        with tempfile.TemporaryDirectory(dir=TOOLS) as tmp:
            build = Path(tmp)
            archive = build / "source.tar"
            run("git", "archive", "-o", archive, revision)
            run("tar", "-xf", archive, "-C", build)
            run(
                UV,
                "export",
                "--locked",
                "--no-dev",
                "--no-emit-project",
                "-o",
                "requirements.txt",
                cwd=build,
            )
            run(UV, "venv", "--python", PYTHON, env, cwd=build)
            python = env / "bin/python"
            run(
                UV,
                "pip",
                "install",
                "--python",
                python,
                "--require-hashes",
                "--default-index",
                INDEX,
                "-r",
                "requirements.txt",
                cwd=build,
            )
            run(UV, "build", "--wheel", "--python", PYTHON, "--default-index", INDEX, cwd=build)
            (wheel,) = (build / "dist").glob("*.whl")
            run(UV, "pip", "install", "--python", python, "--no-deps", wheel, cwd=build)
        preflight(env)
    except BaseException:
        shutil.rmtree(env)
        raise
    return env


def switch_env(new, old):
    live = APP / ".venv"
    if live.is_symlink() or not live.exists():
        with tempfile.TemporaryDirectory(dir=APP) as tmp:
            link = Path(tmp) / "next"
            link.symlink_to(new)
            os.replace(link, live)
        return
    # On the first deployment, exchange the old real directory with the new link
    # in one Linux rename. The old interpreter stays reachable for rollback.
    if not live.is_dir() or old.exists() or old.is_symlink():
        raise ValueError("Unexpected original production environment")
    old.symlink_to(new)
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameat2(-100, os.fsencode(old), -100, os.fsencode(live), 2) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
    except BaseException:
        old.unlink()
        raise


def state(unit):
    return run("systemctl", "show", "-p", "ActiveState", "--value", unit, capture=True).strip()


@contextmanager
def pause_timers():
    paused = []
    try:
        for job in JOBS:
            timer = job + ".timer"
            if state(timer) == "active":
                paused.append(timer)
                run("systemctl", "stop", timer)
        if any(state(job + ".service") not in {"inactive", "failed"} for job in JOBS):
            raise ValueError("A scheduled job is running; retry after it finishes")
        yield
    finally:
        if paused:
            run("systemctl", "start", *paused)


def healthy():
    http = build_opener(ProxyHandler({}))
    for _ in range(20):
        try:
            with http.open("http://127.0.0.1:8000/health", timeout=2) as reply:
                body = json.load(reply)
            if (
                body.get("status") == "ok"
                and body.get("service") == "SleepScape"
                and state(WEB) == "active"
            ):
                return
        except (OSError, ValueError, URLError):
            pass
        time.sleep(1)
    raise RuntimeError("SleepScape health check failed")


def save_backup():
    # The child restores the private umask before creating any runtime evidence.
    run(
        "runuser",
        "-u",
        "sleepscape",
        "--",
        "env",
        "PYTHONDONTWRITEBYTECODE=1",
        APP / ".venv/bin/python",
        "-c",
        "import os; os.umask(0o077); from pathlib import Path; "
        "from sleepscape.config import Settings; "
        "from sleepscape.services.backup import create_backup, check_restore; "
        "s=Settings(); b=create_backup(s); "
        "r=check_restore(s, Path(b['backup_path'])); "
        "raise SystemExit(0 if b['status']==r['status']=='verified' else 1)",
    )


def install_updater():
    source = APP / "deploy/release.py"
    if source.is_file():
        with tempfile.TemporaryDirectory(dir=TOOLS) as tmp:
            staged = Path(tmp) / "release.py"
            shutil.copyfile(source, staged)
            staged.chmod(0o755)
            os.replace(staged, TOOLS / "release.py")


def deploy(revision, baseline):
    adopt(baseline)
    if git("remote", "get-url", "origin") != ORIGIN:
        raise ValueError("Unexpected production Git origin")
    git("diff", "--quiet", "HEAD", "--")
    git("fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main")
    target = revision or git("rev-parse", "refs/remotes/origin/main")
    check_tree(APP, target)
    git("merge-base", "--is-ancestor", target, "origin/main")
    old = git("rev-parse", "HEAD")
    live = APP / ".venv"
    old_env = live.resolve() if live.is_symlink() else ENVIRONMENTS / old
    if old == target and live.is_symlink() and old_env == ENVIRONMENTS / target:
        preflight(old_env)
        healthy()
        install_updater()
        print(f"Already running {target}")
        return
    had_env = live.is_dir()
    database = APP / "data/sleepscape.sqlite3"
    if not had_env and (live.is_symlink() or live.exists() or database.exists()):
        raise ValueError("Existing installation has no working production environment")
    if had_env and not live.is_symlink() and old == target:
        old_env = ENVIRONMENTS / ("pre-git-" + old)
    candidate = prepare(target)
    with pause_timers():
        if database.is_file():
            save_backup()
        git("checkout", "--quiet", "--detach", "--no-overwrite-ignore", target)
        switched = False
        try:
            switch_env(candidate, old_env)
            switched = True
            preflight(live)
            run("systemctl", "restart", WEB)
            healthy()
            install_updater()
        except BaseException:
            if switched:
                if had_env:
                    switch_env(old_env, candidate)
                else:
                    run("systemctl", "stop", WEB)
                    live.unlink()
            git("checkout", "--quiet", "--detach", "--no-overwrite-ignore", old)
            if switched and had_env:
                run("systemctl", "restart", WEB)
                healthy()
            raise
    print(f"Running {target}; previous commit {old}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="full GitHub main commit ID (default: latest main)")
    parser.add_argument("--adopt-current", help="verified current commit for the initial migration")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("run on the SleepScape server as root")
    os.umask(0o022)
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    ENVIRONMENTS.mkdir(mode=0o755, exist_ok=True)
    with (TOOLS / ".release.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy(args.revision, args.adopt_current)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
