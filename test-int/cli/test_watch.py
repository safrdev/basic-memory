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

import asyncio
import os
import signal
import subprocess
import sys
from collections.abc import Callable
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


# ---------------------------------------------------------------------------
# startup indexing: bm watch replicates the MCP recipe (recover + background
# initial project index) so edits made while the watcher was down are indexed
# on the next start. _run_watcher lives in cli/** (coverage-omitted), so these
# prove the behavior through the real recipe and the real shutdown path.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_watch_startup_recipe_indexes_pre_start_edit(
    app_config, config_manager, test_project, project_config, engine_factory
) -> None:
    """An edit made before bm watch starts is indexed by the startup recipe.

    The defining regression: _run_watcher now runs the MCP startup recipe
    (recover + a background run_initial_project_index), so a file that changed
    while no watcher was running is indexed on the next start — without any
    further file event. The recipe is assembled exactly as _run_watcher
    assembles it (mirroring test_watch_dependency_assembly_indexes_a_new_file).
    """
    from basic_memory.index.local_project import LocalProjectIndexRuntimeFactory
    from basic_memory.services.initialization import (
        recover_project_materializations,
        run_initial_project_index,
    )

    _, session_maker = engine_factory

    # Create a note while NO watcher / indexer is running.
    note_path = project_config.home / "pre-start-note.md"
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.write_text(
        "# Pre-start Note\n\n- [note] edited before the watcher started\n",
        encoding="utf-8",
    )

    # Run the MCP startup recipe exactly as _run_watcher does: recover, then an
    # incremental project index (force_full defaults to False). read_cache is
    # omitted (None), matching the CLI.
    await recover_project_materializations(test_project, session_maker)
    await run_initial_project_index(
        test_project,
        runtime_factory=LocalProjectIndexRuntimeFactory(),
    )

    async with db.scoped_session(session_maker) as session:
        entity = await EntityRepository(project_id=test_project.id).get_by_file_path(
            session, "pre-start-note.md"
        )

    assert entity is not None
    assert entity.file_path == "pre-start-note.md"


@POSIX_ONLY
@pytest.mark.asyncio
async def test_run_watcher_cancels_background_index_on_stop(
    app_config, config_manager, test_project, project_config, engine_factory, monkeypatch
) -> None:
    """Stopping bm watch cancels the in-flight background startup index.

    Exercises _run_watcher's shutdown path: the SIGTERM handler (_request_stop)
    cancels the background index task before the watcher task, so no pending
    task outlives the watcher (no "Task was destroyed but it is pending").
    """
    from basic_memory.cli.commands.watch import _run_watcher
    from basic_memory.services import initialization as init_module

    # config_manager / project_config are fixtures that set up the env; only
    # app_config is passed to _run_watcher. engine_factory aligns db._engine,
    # so _run_watcher's get_or_create_db reuses the test engine (no patching).
    del config_manager, project_config

    # Recovery is irrelevant to the lifecycle under test; short-circuit it.
    async def fake_recover(project, session_maker, *, read_cache=None):  # noqa: ANN001
        del project, session_maker, read_cache
        return None

    monkeypatch.setattr(init_module, "recover_project_materializations", fake_recover)

    # The background index stays pending until cancelled, recording the
    # cancellation so the test can assert it without holding a task reference.
    index_started = asyncio.Event()
    index_cancelled = asyncio.Event()

    async def fake_index(project, *, runtime_factory):  # noqa: ANN001
        del project, runtime_factory
        index_started.set()
        try:
            await asyncio.Event().wait()  # block until cancelled
        except asyncio.CancelledError:
            index_cancelled.set()
            raise

    monkeypatch.setattr(init_module, "run_initial_project_index", fake_index)

    # WatchService.run() blocks (the watch loop); signals readiness once entered.
    watch_ready = asyncio.Event()

    class _BlockingWatchService:
        def __init__(self, **kwargs):  # noqa: ANN003
            del kwargs

        async def run(self) -> None:
            watch_ready.set()
            await asyncio.Event().wait()  # block until cancelled

    monkeypatch.setattr("basic_memory.index.watch_service.WatchService", _BlockingWatchService)

    # Capture the SIGTERM handler _run_watcher installs so the test can invoke
    # the real _request_stop path without sending an OS signal to the process.
    loop = asyncio.get_running_loop()
    original_add_signal_handler = loop.add_signal_handler
    stop_handlers: list[Callable[[], None]] = []

    def capturing_add_signal_handler(sig, callback, *args):  # noqa: ANN001, ANN002
        if sig == signal.SIGTERM:
            stop_handlers.append(callback)
            return
        return original_add_signal_handler(sig, callback, *args)

    monkeypatch.setattr(loop, "add_signal_handler", capturing_add_signal_handler)

    watcher_task = asyncio.create_task(_run_watcher(app_config, test_project.name))

    # Both the watch loop and the background index are now in-flight.
    await asyncio.wait_for(watch_ready.wait(), timeout=10)
    await asyncio.wait_for(index_started.wait(), timeout=10)

    # Trigger the real stop path (_request_stop): cancel the index task, then
    # the watcher task. The watcher ends via CancelledError — graceful, exactly
    # as the bm watch command treats SIGTERM.
    stop_handlers[0]()
    with pytest.raises(asyncio.CancelledError):
        await watcher_task

    # The background index was cancelled (not abandoned).
    await asyncio.wait_for(index_cancelled.wait(), timeout=5)
    assert index_cancelled.is_set()

    # No stray task lingers on the loop (clean shutdown, no leak).
    pending = [t for t in asyncio.all_tasks(loop) if t is not asyncio.current_task()]
    assert pending == []



@POSIX_ONLY
@pytest.mark.asyncio
async def test_run_watcher_logs_background_index_error_without_propagating(
    app_config, config_manager, test_project, project_config, engine_factory, monkeypatch
) -> None:
    """A non-cancellation failure in the startup index is logged, not propagated.

    Mirrors the MCP's index_project_background guard: the background task wraps
    run_initial_project_index in try/except so a scan failure is logged (not a
    silent "Task exception was never retrieved") and the watch loop is unaffected.
    """
    from basic_memory.cli.commands.watch import _run_watcher
    from basic_memory.services import initialization as init_module

    del config_manager, project_config  # fixtures set up the env; unused directly

    async def fake_recover(project, session_maker, *, read_cache=None):  # noqa: ANN001
        del project, session_maker, read_cache
        return None

    monkeypatch.setattr(init_module, "recover_project_materializations", fake_recover)

    # The startup index raises a non-cancellation error — the exact case the guard
    # must swallow + log. index_done signals the raise has occurred.
    index_done = asyncio.Event()

    async def failing_index(project, *, runtime_factory):  # noqa: ANN001
        del project, runtime_factory
        try:
            raise RuntimeError("boom: startup index failed")
        finally:
            index_done.set()

    monkeypatch.setattr(init_module, "run_initial_project_index", failing_index)

    # Capture the background index task so we can assert its exception state.
    captured_tasks: list[asyncio.Task[None]] = []
    original_create_task = asyncio.create_task

    def capture_create_task(coro):  # noqa: ANN001
        task = original_create_task(coro)
        if getattr(getattr(coro, "cr_code", None), "co_name", "") == "index_project_background":
            captured_tasks.append(task)
        return task

    monkeypatch.setattr("basic_memory.cli.commands.watch.asyncio.create_task", capture_create_task)

    # WatchService.run() lets the index task raise (then get caught) and returns,
    # proving the watch loop is unaffected by the index failure.
    class _YieldingWatchService:
        def __init__(self, **kwargs):  # noqa: ANN003
            del kwargs

        async def run(self) -> None:
            await index_done.wait()
            await asyncio.sleep(0)  # let the guard's except run to completion

    monkeypatch.setattr("basic_memory.index.watch_service.WatchService", _YieldingWatchService)

    # _run_watcher installs a SIGTERM handler; stub it (irrelevant here) so it
    # does not register on the test loop.
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "add_signal_handler", lambda *a, **k: None)

    # Completes normally: the index error is caught inside the background task.
    await _run_watcher(app_config, test_project.name)

    assert len(captured_tasks) == 1
    index_task = captured_tasks[0]
    # The guard swallowed the error — the task has no un-retrieved exception.
    # (Without the guard this would raise RuntimeError / exception() != None.)
    await asyncio.wait_for(index_task, timeout=5)
    assert index_task.exception() is None