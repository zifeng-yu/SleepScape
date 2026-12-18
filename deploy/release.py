#!/usr/bin/env python3
"""Deploy a GitHub main commit on the SleepScape Linux host."""

import argparse
import ctypes
import fcntl
import json
import os
import re
import shutil
import signal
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


def own_public_files(repository):
    """Adopt only Git-tracked paths and their parent directories."""
    tracked = git("ls-files", "-z", cwd=repository).split("\0")
    paths = set()
    for name in filter(None, tracked):
        entry = Path(name)
        paths.add(APP / entry)
        paths.update(APP / parent for parent in entry.parents if parent != Path("."))
    owner = APP.stat()
    for path in paths:
        info = path.lstat()
        if (info.st_uid, info.st_gid) != (owner.st_uid, owner.st_gid):
            os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)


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
        own_public_files(tree)
        metadata.chmod(0o700)
        metadata.rename(APP / ".git")


def run_as_service(env, code):
    """Run the selected interpreter with private file permissions, even during installation."""
    run(
        "runuser",
        "-u",
        "sleepscape",
        "--",
        "env",
        "PYTHONDONTWRITEBYTECODE=1",
        env / "bin/python",
        "-c",
        "import os; os.umask(0o077); " + code,
    )


def preflight(env):
    run_as_service(
        env,
        "from sleepscape.app import create_app; from sleepscape.cli import main; create_app()",
    )


def prepare(revision):
    env = ENVIRONMENTS / revision
    pending = ENVIRONMENTS / (".building-" + revision)
    if pending.is_file():
        # A killed build may leave a partial environment. Only discard our own
        # unfinished candidate, never the environment serving the application.
        if env.resolve() == (APP / ".venv").resolve():
            raise ValueError("Incomplete marker on the active environment")
        if env.exists():
            shutil.rmtree(env)
        pending.unlink()
    if env.exists():
        preflight(env)
        return env
    pending.touch(exist_ok=False)
    try:
        env.mkdir()
        with tempfile.TemporaryDirectory(dir=TOOLS) as tmp:
            build = Path(tmp)
            archive = build / "source.tar"
            run("git", "archive", "-o", archive, revision)
            run("tar", "-xf", archive, "-C", build)
            run(
                UV,
                "export",
                "--python",
                PYTHON,
                "--no-python-downloads",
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
        if env.exists():
            shutil.rmtree(env)
        raise
    finally:
        pending.unlink(missing_ok=True)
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
    run_as_service(
        APP / ".venv",
        """
from pathlib import Path
from sleepscape.config import Settings
from sleepscape.services.backup import backup_and_check_restore
from sleepscape.storage.ledger import fsync_directory

settings = Settings()
saved, restored = backup_and_check_restore(settings)
if not (saved['status'] == restored['status'] == 'verified' and restored['source_counts_match']):
    raise RuntimeError('Unverified deployment backup')
source = settings.data_dir / saved['backup_path']
folder = source.parent / 'release'
folder.mkdir(mode=0o700, exist_ok=True)
dest = folder / 'latest.sqlite3'
if folder.is_symlink() or dest.is_symlink() or any(
    Path(str(dest) + suffix).exists() for suffix in ('-wal', '-shm', '-journal')
):
    raise RuntimeError('Unsafe deployment backup destination')
os.replace(source, dest)
fsync_directory(folder)
fsync_directory(source.parent)
""",
    )


def check_database_compatibility(env):
    """A code rollback must be able to read all facts and audits retained since deployment."""
    run_as_service(
        env,
        "from pathlib import Path; "
        "from sleepscape.services.backup import _readonly, _validate; "
        "db=_readonly(Path('data/sleepscape.sqlite3')); "
        "db.execute('BEGIN'); _validate(db); db.close()",
    )


def install_updater():
    source = APP / "deploy/release.py"
    if source.is_file():
        with tempfile.TemporaryDirectory(dir=TOOLS) as tmp:
            staged = Path(tmp) / "release.py"
            shutil.copyfile(source, staged)
            staged.chmod(0o755)
            os.replace(staged, TOOLS / "release.py")


def prune_releases(current, previous):
    """Under the release lock, retain the active environment and its direct fallback."""
    live = APP / ".venv"
    if not live.is_symlink() or live.resolve(strict=True) != current or ENVIRONMENTS.is_symlink():
        raise ValueError("Unexpected live environment")
    candidates = []
    for path in ENVIRONMENTS.iterdir():
        if path in (current, previous) or not SHA.fullmatch(path.name):
            continue
        if path.is_symlink() or not (path / "pyvenv.cfg").is_file():
            continue
        if not (path / "lib/python3.12/site-packages/sleepscape/__init__.py").is_file():
            continue
        if any((path / name).exists() for name in PRIVATE):
            continue
        candidates.append(path)
    if not candidates:
        return
    # An interactive job may still have an older interpreter or package open.
    busy = set()
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            refs = (proc / "cmdline").read_bytes() + (proc / "maps").read_bytes()
            for link in (proc / "cwd", proc / "exe", *(proc / "fd").iterdir()):
                try:
                    refs += os.fsencode(os.readlink(link))
                except FileNotFoundError:
                    continue
            busy.update(path for path in candidates if os.fsencode(path) in refs)
        except (ProcessLookupError, FileNotFoundError):
            continue
    for path in candidates:
        if path not in busy and not path.is_symlink() and live.resolve(strict=True) == current:
            shutil.rmtree(path)
            print(f"Removed inactive release {path.name}")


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
        if state(WEB) != "active":
            run("systemctl", "start", WEB)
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
            check_database_compatibility(candidate)
        try:
            git("checkout", "--quiet", "--detach", "--no-overwrite-ignore", target)
            switch_env(candidate, old_env)
            preflight(live)
            run("systemctl", "restart", WEB)
            healthy()
            install_updater()
        except BaseException:
            switched = live.is_symlink() and live.resolve() == candidate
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
    if had_env:
        try:
            prune_releases(candidate, old_env)
        except (OSError, ValueError) as exc:
            print(f"Release cleanup incomplete: {exc}", file=sys.stderr)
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

    def interrupt(signum, _frame):
        raise InterruptedError(f"Deployment interrupted by signal {signum}")

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    ENVIRONMENTS.mkdir(mode=0o755, exist_ok=True)
    with (TOOLS / ".release.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        deploy(args.revision, args.adopt_current)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
