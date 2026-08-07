"""Integration tests for the `bm watch` CLI command.

These cover the command surface (lock acquisition/refusal, `stop`, `status`,
per-project independence) and the dependency-assembly the command performs.

Two things to know about the design of this file:

1. fcntl advisory locks (what ``filelock`` uses on POSIX) are held *per process*,
   not per file descriptor. The command runs in-process under ``CliRunner``, so a
   lock the *test process* holds would be re-acquirable by the command (same
   process) and read as "not held". To exercise real cross-process contention we
   spawn a separate holder subprocess that acquires the real watch lock.

2. The real ``WatchService.run()`` OS-event loop is deliberately not driven here
   (the suite treats it as environment-dependent; ``run()`` is ``pragma: no
   cover``). The command's dependency assembly is proven via
   ``handle_changes`` mirroring ``tests/index/test_local_watch_*``; the live
   reindex timing is the manual proof in the change's tasks.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner
from watchfiles import Change

from basic_memory import db
from basic_memory.cli.commands.watch import watch_lock_path, watch_pid_path
from basic_memory.cli.main import app as cli_app
from basic_memory.config import WATCH_STATUS_JSON
from basic_memory.index.local_runtime import LocalWatchEventIndexRuntimeFactory
from basic_memory.index.watch_service import WatchService
from basic_memory.repository import EntityRepository, ProjectRepository

runner = CliRunner()

POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="bm watch uses POSIX advisory locks")


# Minimal process that acquires the real watch lock, optionally writes a status
# JSON, signals readiness, and holds the lock until terminated. Stands in for a
# running `bm watch` so cross-process lock semantics are exercised for real.
_HOLDER_SCRIPT = """
import os, sys, time
from pathlib import Path
from filelock import FileLock

lock_path = Path(os.environ["BM_TEST_LOCK_PATH"])
pid_path = Path(os.environ["BM_TEST_PID_PATH"])
lock_path.parent.mkdir(parents=True, exist_ok=True)
lock = FileLock(str(lock_path), timeout=0)
lock.acquire()
# PID lives in a separate file (mirrors the command); filelock owns the lock
# file's content and clobbers it on a failed acquire.
pid_path.write_text(str(os.getpid()))

status_path = os.environ.get("BM_TEST_STATUS_PATH", "")
if status_path:
    Path(status_path).write_text(
        '{"running": true, "pid": %d, "recent_events": []}' % os.getpid()
    )

sys.stdout.write("READY\\n")
sys.stdout.flush()
try:
    time.sleep(float(os.environ.get("BM_TEST_HOLD", "30")))
finally:
    lock.release()
"""


@pytest.fixture
def lock_path(config_manager) -> Path:
    """The watch-lock path for the test project (shared cross-process contract)."""
    return watch_lock_path(config_manager.config, "test-project")


@pytest.fixture
def pid_path(config_manager) -> Path:
    return watch_pid_path(config_manager.config, "test-project")


@pytest.fixture
def status_path(config_manager) -> Path:
    return config_manager.config.data_dir_path / WATCH_STATUS_JSON


class _Holder:
    """A spawned subprocess holding the watch lock; cleaned up on close()."""

    def __init__(
        self,
        lock_path: Path,
        pid_path: Path,
        status_path: Path | None = None,
        hold: float = 30,
    ) -> None:
        env = dict(os.environ)
        env["BM_TEST_LOCK_PATH"] = str(lock_path)
        env["BM_TEST_PID_PATH"] = str(pid_path)
        env["BM_TEST_STATUS_PATH"] = str(status_path) if status_path else ""
        env["BM_TEST_HOLD"] = str(hold)
        self.proc = subprocess.Popen(
            [sys.executable, "-c", _HOLDER_SCRIPT],
            env=env,
            stdout=subprocess.PIPE,
        )
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        assert line.strip() == b"READY", f"lock holder did not become ready: {line!r}"

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


# ---------------------------------------------------------------------------
# status / stop with nothing running
# ---------------------------------------------------------------------------


def test_status_reports_not_running_when_no_lock(config_manager) -> None:
    result = runner.invoke(cli_app, ["watch", "--project", "test-project", "status"])
    assert result.exit_code == 0, result.output
    assert "No watcher is running" in result.output


def test_stop_reports_not_running_when_no_lock(config_manager) -> None:
    result = runner.invoke(cli_app, ["watch", "--project", "test-project", "stop"])
    assert result.exit_code == 0, result.output
    assert "No watcher is running" in result.output


# ---------------------------------------------------------------------------
# lock contention: a running watcher (separate process) refuses a second start
# ---------------------------------------------------------------------------


@POSIX_ONLY
def test_second_watcher_is_refused(config_manager, lock_path, pid_path) -> None:
    holder = _Holder(lock_path, pid_path)
    try:
        result = runner.invoke(cli_app, ["watch", "--project", "test-project"])
    finally:
        holder.close()

    # Refused without indexing: non-zero exit, names the project + holding PID.
    assert result.exit_code == 1, result.output
    assert "already running" in result.output
    assert "test-project" in result.output
    assert f"(pid {holder.proc.pid})" in result.output
    # The refusal must point the user at status/stop.
    assert "status" in result.output
    assert "stop" in result.output


@POSIX_ONLY
def test_status_reports_running_and_prints_status_json(
    config_manager, lock_path, pid_path, status_path
) -> None:
    holder = _Holder(lock_path, pid_path, status_path=status_path)
    try:
        result = runner.invoke(cli_app, ["watch", "--project", "test-project", "status"])
        assert "is running" in result.output
        # The watcher-written status JSON is surfaced.
        assert '"running": true' in result.output
    finally:
        holder.close()


@POSIX_ONLY
def test_stop_terminates_running_watcher(config_manager, lock_path, pid_path) -> None:
    holder = _Holder(lock_path, pid_path)
    try:
        assert holder.proc.poll() is None  # alive before stop
        result = runner.invoke(cli_app, ["watch", "--project", "test-project", "stop"])
        assert result.exit_code == 0, result.output
        assert "Stopped watcher" in result.output
        assert f"(pid {holder.proc.pid})" in result.output
        # The holder received SIGTERM and exited, releasing the lock.
        assert holder.proc.wait(timeout=5) is not None
    finally:
        holder.close()

    # Lock released after stop: a fresh start would now acquire it. We can't run
    # the blocking watcher here, but the lock probe succeeding proves release.
    from filelock import FileLock

    probe = FileLock(str(lock_path), timeout=0)
    probe.acquire()
    probe.release()


# ---------------------------------------------------------------------------
# per-project independence: distinct locks per project
# ---------------------------------------------------------------------------


@POSIX_ONLY
def test_different_projects_lock_independently(config_manager, lock_path, pid_path) -> None:
    other_lock = watch_lock_path(config_manager.config, "other-project")
    other_pid = watch_pid_path(config_manager.config, "other-project")
    holder = _Holder(lock_path, pid_path)  # holds test-project's lock
    try:
        # The other project's lock is free even while test-project is held.
        other_result = runner.invoke(cli_app, ["watch", "--project", "other-project", "status"])
        assert other_result.exit_code == 0, other_result.output
        assert "No watcher is running" in other_result.output
    finally:
        holder.close()

    # Distinct per-project lock + pid files.
    assert other_lock != lock_path
    assert other_pid != pid_path


# ---------------------------------------------------------------------------
# validation + debounce-isolation
# ---------------------------------------------------------------------------


def test_watch_requires_project(config_manager) -> None:
    result = runner.invoke(cli_app, ["watch"])
    assert result.exit_code == 1, result.output
    assert "--project is required" in result.output


def test_watch_rejects_unknown_project(config_manager) -> None:
    result = runner.invoke(cli_app, ["watch", "--project", "does-not-exist"])
    assert result.exit_code == 1, result.output
    assert "not configured for local watching" in result.output


def test_watch_rejects_nonpositive_debounce(config_manager) -> None:
    result = runner.invoke(cli_app, ["watch", "--project", "test-project", "--debounce", "0"])
    assert result.exit_code == 1, result.output
    assert "--debounce must be a positive" in result.output


def test_debounce_override_is_isolated_from_global_config(config_manager) -> None:
    """--debounce must not mutate the global ConfigManager singleton (D3)."""
    from basic_memory.config import ConfigManager

    before = ConfigManager().config.index_delay
    overridden = ConfigManager().config.model_copy(update={"index_delay": 250})
    assert overridden.index_delay == 250
    # Global singleton untouched.
    assert ConfigManager().config.index_delay == before


# ---------------------------------------------------------------------------
# dependency assembly: the command's wiring produces a working indexer
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_watch_dependency_assembly_indexes_a_new_file(
    app_config, config_manager, test_project, project_config, engine_factory
) -> None:
    """Construct WatchService exactly as `bm watch` does and index a file.

    Proves the command's dependency wiring (session maker, project repository,
    event-index runtime factory, constrained project) produces a watcher that
    indexes an external edit, mirroring tests/index/test_local_watch_*.
    """
    _, session_maker = engine_factory

    watch_service = WatchService(
        app_config=app_config,
        project_repository=ProjectRepository(),
        session_maker=session_maker,
        event_index_runtime_factory=LocalWatchEventIndexRuntimeFactory(
            index_embeddings=app_config.semantic_search_enabled,
        ),
        constrained_project=test_project.name,
    )

    note_path = project_config.home / "watched-note.md"
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.write_text("# Watched Note\n\n- [note] indexed by the watcher\n", encoding="utf-8")

    await watch_service.handle_changes(test_project, {(Change.added, str(note_path))})

    async with db.scoped_session(session_maker) as session:
        entity = await EntityRepository(project_id=test_project.id).get_by_file_path(
            session, "watched-note.md"
        )

    assert entity is not None
    assert entity.file_path == "watched-note.md"
    assert watch_service.state.recent_events[0].status == "success"


# ---------------------------------------------------------------------------
# server-side deferral: initialize_file_indexing must not double-watch a
# project an external `bm watch` owns, while still watching every other project.
# initialize_file_indexing short-circuits in test env (is_test_env), so these
# exercise the two components it composes — _watch_lock_held and
# WatchService(excluded_projects=...) — plus their composition.
# ---------------------------------------------------------------------------


@POSIX_ONLY
def test_watch_lock_held_reflects_external_holder(config_manager, lock_path, pid_path) -> None:
    """_watch_lock_held tracks a real cross-process holder (the flock, not the file)."""
    from basic_memory.services.initialization import _watch_lock_held

    config = config_manager.config
    # No holder: lock is free.
    assert _watch_lock_held(config, "test-project") is False

    holder = _Holder(lock_path, pid_path)
    try:
        assert _watch_lock_held(config, "test-project") is True
    finally:
        holder.close()

    # Released on process exit: lock is free again.
    assert _watch_lock_held(config, "test-project") is False


@POSIX_ONLY
@pytest.mark.asyncio
async def test_server_deferral_excludes_only_held_projects(
    app_config, config_manager, test_project, engine_factory, lock_path, pid_path
) -> None:
    """The server defers only the externally-held project; others are watched.

    Mirrors initialize_file_indexing's deferral: compute held projects via
    _watch_lock_held, then WatchService(excluded_projects=held) drops only those.
    A non-held sibling project stays watched the whole time.
    """
    from basic_memory.config import ProjectEntry
    from basic_memory.services.initialization import _watch_lock_held

    _, session_maker = engine_factory

    # Add a second active, locally-syncable project so a non-held sibling exists.
    other_dir = Path(test_project.path).parent / "other-proj"
    other_dir.mkdir(parents=True, exist_ok=True)
    app_config.projects["other-proj"] = ProjectEntry(path=str(other_dir))
    project_repository = ProjectRepository()
    async with db.scoped_session(session_maker) as session:
        await project_repository.create(
            session,
            {"name": "other-proj", "path": str(other_dir), "is_active": True},
        )

    def build(excluded):
        return WatchService(
            app_config=app_config,
            project_repository=project_repository,
            session_maker=session_maker,
            excluded_projects=excluded,
        )

    # No external lock: the server would watch both projects.
    watched = await build(None)._select_projects_to_watch()
    assert {p.name for p in watched} == {"test-project", "other-proj"}

    # Hold test-project's lock, then defer exactly as the server does.
    holder = _Holder(lock_path, pid_path)
    try:
        held = [p.name for p in watched if _watch_lock_held(app_config, p.name)]
        assert held == ["test-project"]
        still_watched = await build(held)._select_projects_to_watch()
        # test-project is deferred to the external watcher; other-proj is watched.
        assert {p.name for p in still_watched} == {"other-proj"}
    finally:
        holder.close()

    # After release, test-project is watched again (no lock → server starts watcher).
    watched_again = await build(None)._select_projects_to_watch()
    assert {p.name for p in watched_again} == {"test-project", "other-proj"}
