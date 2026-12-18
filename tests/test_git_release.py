"""Exercise the deployment transaction with disposable Git commits and no real service."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "git_release", Path(__file__).resolve().parents[1] / "deploy/release.py"
)
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


def test_private_checks_use_service_account_and_selected_interpreter(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(release, "APP", tmp_path)
    monkeypatch.setattr(release, "run", lambda *args: calls.append(args))
    candidate = tmp_path / "candidate"
    release.preflight(candidate)
    release.save_backup()
    release.check_database_compatibility(candidate)
    for call, env in zip(calls, (candidate, tmp_path / ".venv", candidate), strict=True):
        assert call[:-1] == (
            "runuser",
            "-u",
            "sleepscape",
            "--",
            "env",
            "PYTHONDONTWRITEBYTECODE=1",
            env / "bin/python",
            "-c",
        )
        assert call[-1].startswith("import os; os.umask(0o077); ")
        compile(call[-1], "<service-check>", "exec")


@pytest.fixture
def installation(tmp_path, monkeypatch):
    origin, app, tools = (tmp_path / name for name in ("origin", "runtime", "tools"))
    for path in (origin, app, tools):
        path.mkdir()
    envs = tools / "releases"
    envs.mkdir()
    monkeypatch.setattr(release, "APP", app)
    monkeypatch.setattr(release, "TOOLS", tools)
    monkeypatch.setattr(release, "ENVIRONMENTS", envs)
    monkeypatch.setattr(release, "ORIGIN", str(origin))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    git = release.git
    git("init", "-b", "main", cwd=origin)
    git("config", "user.email", "test@localhost", cwd=origin)
    git("config", "user.name", "Fixture", cwd=origin)
    (origin / "code").write_text("base")
    git("add", "code", cwd=origin)
    git("commit", "-qm", "initial", cwd=origin)
    old = git("rev-parse", "HEAD", cwd=origin)
    (app / "code").write_text("base")
    (app / ".env").write_text("private synthetic setting")
    (envs / old).mkdir()
    (app / ".venv").symlink_to(envs / old)
    (origin / "code").write_text("updated")
    git("commit", "-qam", "new", cwd=origin)
    target = git("rev-parse", "HEAD", cwd=origin)
    (envs / target).mkdir()
    monkeypatch.setattr(release, "prepare", lambda sha: envs / sha)
    monkeypatch.setattr(release, "preflight", lambda env: None)
    monkeypatch.setattr(release, "save_backup", lambda: None)
    monkeypatch.setattr(release, "check_database_compatibility", lambda env: None)
    monkeypatch.setattr(release, "healthy", lambda: None)
    monkeypatch.setattr(
        release,
        "state",
        lambda unit: "active" if unit.endswith(".timer") or unit == release.WEB else "inactive",
    )
    calls = []
    runner = release.run

    def run(*args, **kwargs):
        if args[0] == "systemctl":
            calls.append(args)
            return
        return runner(*args, **kwargs)

    monkeypatch.setattr(release, "run", run)
    return old, target, calls


def test_verified_adoption_rollout_and_rollback(installation):
    old, target, calls = installation
    release.deploy(target, old)
    assert release.git("rev-parse", "HEAD") == target
    assert (release.APP / ".venv").resolve() == release.ENVIRONMENTS / target
    assert (release.APP / ".env").read_text() == "private synthetic setting"
    assert calls[-1] == ("systemctl", "start", "garmin-sync.timer", "maintenance.timer")
    calls.clear()
    release.deploy(None, None)
    assert calls == []
    release.deploy(old, None)
    assert (release.APP / "code").read_text() == "base"
    assert (release.APP / ".venv").resolve() == release.ENVIRONMENTS / old


def test_failed_health_check_restores_running_release(installation, monkeypatch):
    old, target, calls = installation
    checked = []

    def check():
        checked.append(release.git("rev-parse", "HEAD"))
        if len(checked) == 1:
            raise RuntimeError("failed health")

    monkeypatch.setattr(release, "healthy", check)
    with pytest.raises(RuntimeError, match="failed health"):
        release.deploy(target, old)
    assert checked == [target, old]
    assert (release.APP / ".venv").resolve() == release.ENVIRONMENTS / old
    assert calls.count(("systemctl", "restart", release.WEB)) == 2
    assert calls[-1][1] == "start"


def test_adoption_refuses_changed_source_before_attaching_git(installation):
    old, target, _ = installation
    (release.APP / "code").write_text("local change")
    with pytest.raises(subprocess.CalledProcessError):
        release.deploy(target, old)
    assert not (release.APP / ".git").exists()
    assert (release.APP / "code").read_text() == "local change"


def test_reserved_runtime_paths_are_not_checked_out(installation):
    old, _, calls = installation
    origin = Path(release.ORIGIN)
    (origin / ".env").write_text("synthetic")
    release.git("add", ".env", cwd=origin)
    release.git("commit", "-qm", "reserved", cwd=origin)
    with pytest.raises(ValueError, match="Reserved runtime path"):
        release.deploy(None, old)
    assert (release.APP / ".env").read_text() == "private synthetic setting"
    assert calls == []


@pytest.mark.skipif(sys.platform != "linux", reason="Initial atomic directory exchange uses Linux")
def test_first_switch_retains_the_real_environment(installation):
    old, target, _ = installation
    live = release.APP / ".venv"
    live.unlink()
    live.mkdir()
    (live / "keep").touch()
    marker = release.ENVIRONMENTS / old
    marker.rmdir()
    release.switch_env(release.ENVIRONMENTS / target, marker)
    assert live.resolve() == release.ENVIRONMENTS / target
    assert (marker / "keep").is_file()
    release.switch_env(marker, release.ENVIRONMENTS / target)
    assert (live / "keep").is_file()


def test_running_job_restores_only_previously_active_timers(installation, monkeypatch):
    old, target, calls = installation
    active = {"maintenance.timer", "garmin-sync.service"}
    monkeypatch.setattr(release, "state", lambda name: "active" if name in active else "inactive")
    with pytest.raises(ValueError, match="scheduled job"):
        release.deploy(target, old)
    assert calls == [
        ("systemctl", "stop", "maintenance.timer"),
        ("systemctl", "start", "maintenance.timer"),
    ]
    assert release.git("rev-parse", "HEAD") == old


def test_backup_failure_precedes_code_switch(installation, monkeypatch):
    old, target, calls = installation
    database = release.APP / "data/sleepscape.sqlite3"
    database.parent.mkdir()
    database.touch()

    def fail():
        raise ValueError("restore refused")

    monkeypatch.setattr(release, "save_backup", fail)
    with pytest.raises(ValueError, match="restore refused"):
        release.deploy(target, old)
    assert release.git("rev-parse", "HEAD") == old
    assert (release.APP / ".venv").resolve() == release.ENVIRONMENTS / old
    assert not any(args[1] == "restart" for args in calls)


def test_first_start_on_a_new_host(installation):
    old, target, _ = installation
    (release.APP / ".venv").unlink()
    release.deploy(target, old)
    assert (release.APP / ".venv").resolve() == release.ENVIRONMENTS / target


def test_current_release_starts_a_stopped_web_service(installation, monkeypatch):
    old, target, calls = installation
    release.deploy(target, old)
    calls.clear()
    monkeypatch.setattr(release, "state", lambda unit: "inactive")
    release.deploy(target, None)
    assert calls == [("systemctl", "start", release.WEB)]


def test_partial_build_recovery_preserves_active_environment(tmp_path, monkeypatch):
    envs = tmp_path / "envs"
    envs.mkdir()
    active = envs / ("a" * 40)
    active.mkdir()
    (tmp_path / ".venv").symlink_to(active)
    monkeypatch.setattr(release, "APP", tmp_path)
    monkeypatch.setattr(release, "TOOLS", tmp_path)
    monkeypatch.setattr(release, "ENVIRONMENTS", envs)
    marker = envs / (".building-" + active.name)
    marker.touch()
    with pytest.raises(ValueError, match="active environment"):
        release.prepare(active.name)
    assert active.exists() and marker.exists()
    unused = envs / ("b" * 40)
    unused.mkdir()
    (unused / "partial").touch()
    (envs / (".building-" + unused.name)).touch()

    def interrupted(*args, **kwargs):
        assert not (unused / "partial").exists()
        raise InterruptedError("cancelled")

    monkeypatch.setattr(release, "run", interrupted)
    with pytest.raises(InterruptedError, match="cancelled"):
        release.prepare(unused.name)
    assert not unused.exists() and active.exists()


def test_cleanup_preserves_live_previous_and_unknown(installation, tmp_path, monkeypatch):
    old, target, _ = installation
    root = release.ENVIRONMENTS
    previous = root / old
    active = root / target
    release.switch_env(active, previous)
    stale = root / ("c" * 40)
    private = root / ("d" * 40)
    for path in [active, previous, stale, private]:
        package = path / "lib/python3.12/site-packages/sleepscape"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (path / "pyvenv.cfg").touch()
    (private / "data").mkdir()
    link = root / ("b" * 40)
    link.symlink_to(active)
    unknown = root / ("a" * 40)
    unknown.mkdir()
    with pytest.raises(ValueError):
        release.prune_releases(previous, active)
    assert stale.exists()

    # Never inspect the runner's processes. Model a job still using the old interpreter.
    proc = tmp_path / "proc"
    job = proc / "123"
    (job / "fd").mkdir(parents=True)
    (job / "maps").touch()
    (job / "cmdline").write_bytes(bytes(stale / "bin/python"))
    monkeypatch.setattr(release, "Path", lambda name: proc if name == "/proc" else Path(name))
    release.prune_releases(active, previous)
    assert stale.exists()
    (job / "cmdline").write_bytes(b"")
    release.prune_releases(active, previous)
    assert not stale.exists()
    assert all(p.exists() for p in [active, previous, link, private, unknown])


def test_deployment_backup_rotates_only_after_verification(tmp_path, monkeypatch):
    from sleepscape import config
    from sleepscape.services import backup

    settings = config.Settings(_env_file=None, data_dir=tmp_path)
    assert settings.maintenance_keep_count == 2
    monkeypatch.setattr(config, "Settings", lambda: settings)
    path = tmp_path / "backups"
    path.mkdir()
    manual = path / "manual.sqlite3"
    manual.touch()
    source = path / "new.sqlite3"
    dest = path / "release/latest.sqlite3"
    restored = dict(status="verified", source_counts_match=True)

    def save(_):
        return dict(status="verified", backup_path="backups/new.sqlite3"), restored

    monkeypatch.setattr(backup, "backup_and_check_restore", save)
    monkeypatch.setattr(release, "run_as_service", lambda env, code: exec(code, {"os": release.os}))
    for value in [b"first", b"second"]:
        source.write_bytes(value)
        release.save_backup()
        assert dest.read_bytes() == value and not source.exists()
    restored["source_counts_match"] = False
    source.write_bytes(b"incomplete")
    with pytest.raises(RuntimeError):
        release.save_backup()
    assert dest.read_bytes() == b"second" and manual.exists()
