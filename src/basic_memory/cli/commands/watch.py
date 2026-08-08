"""`bm watch` — run the existing WatchService as a standalone foreground process.

This command consumes ``WatchService`` unchanged: it assembles the same
dependencies the MCP server assembles (``services.initialization``.
``initialize_file_indexing``) and calls ``watch_service.run()`` for a single
project.

Usage::

    bm watch --project <name> [--debounce <ms>]   # run (no subcommand)
    bm watch --project <name> stop                 # stop a running watcher
    bm watch --project <name> status               # print watcher status

``--project`` is a group-level option, so it may appear before the subcommand
(``bm watch --project liberator stop``) or after it (``bm watch stop --project
liberator``).
"""

from __future__ import annotations

import asyncio
import os
import signal
from pathlib import Path
from typing import Annotated, Optional

import typer
from filelock import FileLock, Timeout
from loguru import logger
from rich.console import Console

from basic_memory.cli.app import app
from basic_memory.config import WATCH_STATUS_JSON, BasicMemoryConfig, ConfigManager

console = Console()

watch_app = typer.Typer(
    name="watch",
    help="Run the file watcher as a standalone process for one project.",
    invoke_without_command=True,
)


# --- Cross-process watch lock + holder PID -----------------------------------
#
# Two files in the shared per-user data dir (alongside WATCH_STATUS_JSON):
#
#   .watch-<project>.lock  — an OS advisory lock (fcntl flock on POSIX) held by
#                            filelock for the life of the watcher process and
#                            auto-released on process death (crash, signal,
#                            normal exit). This is the mutual-exclusion
#                            primitive (the same library BM uses for inbox
#                            flushes in hooks/inbox.py).
#   .watch-<project>.pid   — the holding process's PID, written by the watcher
#                            after it acquires the lock, so `stop` can target it.
#
# The PID lives in a separate file (not the lock file) because filelock owns the
# lock file's content and clobbers it on a failed acquire — storing the PID
# there is unreliable. The flock, not either file's content, is the source of
# truth for "is a live holder running" (released by the kernel on death).
#
# The path format is a cross-process contract shared with
# services/initialization.py (the server-side lock check mirrors watch_lock_path).


def watch_lock_path(config: BasicMemoryConfig, project: str) -> Path:
    """Return the per-project watch-lock path in the shared data dir."""
    return config.data_dir_path / f".watch-{project}.lock"


def watch_pid_path(config: BasicMemoryConfig, project: str) -> Path:
    """Return the per-project watch-PID path in the shared data dir."""
    return config.data_dir_path / f".watch-{project}.pid"


def _read_pid(pid_path: Path) -> int | None:
    """Return the PID recorded in the pid file, or None if absent/unreadable."""
    try:
        text = pid_path.read_text().strip()
    except OSError:
        return None
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _try_acquire_lock(config: BasicMemoryConfig, project: str) -> FileLock | None:
    """Acquire the watch lock non-blockingly; return the lock, or None if held.

    The data dir is ensured to exist first — filelock creates the lock file but
    not its parent directory, and on a fresh install (or in tests) the per-user
    data dir may not yet exist.
    """
    config.data_dir_path.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(watch_lock_path(config, project)), timeout=0)
    try:
        lock.acquire()
    except Timeout:
        return None
    return lock


def _lock_held(lock_path: Path) -> bool:
    """Return whether a live process currently holds the watch lock.

    The OS advisory lock is the source of truth: it is released by the kernel on
    process death, so a held lock implies a live holder. (Probing empties the
    lock file's content on a failed acquire, but that content is unused — the
    PID lives in the separate pid file.)
    """
    probe = FileLock(str(lock_path), timeout=0)
    try:
        probe.acquire()
    except Timeout:
        return True
    probe.release()
    return False


def _resolve_project(ctx: typer.Context, project: str | None) -> str | None:
    """Resolve the project from the command option or the group callback."""
    if project:
        return project
    parent_params = ctx.parent.params if ctx.parent is not None else {}
    return parent_params.get("project")


# --- run (no subcommand) ------------------------------------------------------


@watch_app.callback(invoke_without_command=True)
def watch(
    ctx: typer.Context,
    project: Annotated[
        Optional[str],
        typer.Option("--project", help="Project name to watch."),
    ] = None,
    debounce: Annotated[
        Optional[int],
        typer.Option(
            "--debounce",
            help="Override index_delay (ms) for this process only.",
        ),
    ] = None,
) -> None:
    """Run the file watcher for one project until stopped."""
    # When a subcommand (stop/status) is invoked, the callback still runs first
    # to parse group options; do not start the watcher in that case.
    if ctx.invoked_subcommand is not None:
        return

    if not project:
        console.print("[red]--project is required.[/red]")
        raise typer.Exit(1)

    config = ConfigManager().config

    # Validate the project is locally watchable before acquiring anything: a
    # project missing from config, or one without an absolute local path, has
    # nothing to watch (config is the source of truth; see is_locally_syncable).
    entry = config.projects.get(project)
    if entry is None or not Path(entry.path).is_absolute():
        console.print(
            f"[red]Project '{project}' is not configured for local watching. "
            "Add it with `bm project add` first.[/red]"
        )
        raise typer.Exit(1)

    # Per-instance debounce override via an isolated config copy (D3). The global
    # ConfigManager singleton is never mutated or persisted.
    if debounce is not None:
        if debounce <= 0:
            console.print("[red]--debounce must be a positive number of milliseconds.[/red]")
            raise typer.Exit(1)
        config = config.model_copy(update={"index_delay": debounce})

    lock = _try_acquire_lock(config, project)
    if lock is None:
        pid = _read_pid(watch_pid_path(config, project))
        holder = f" (pid {pid})" if pid is not None else ""
        console.print(
            f"[red]A watcher is already running for project '{project}'{holder}.[/red]\n"
            f"Check with [cyan]bm watch --project {project} status[/cyan] "
            f"or stop it with [cyan]bm watch --project {project} stop[/cyan]."
        )
        raise typer.Exit(1)

    # Record the holding PID in the pid file so `stop` can target this process.
    # The OS advisory lock (the .lock file's flock) — not this file — is what
    # guarantees mutual exclusion; the pid file only identifies the holder.
    watch_pid_path(config, project).write_text(str(os.getpid()))

    try:
        asyncio.run(_run_watcher(config, project))
    except (asyncio.CancelledError, KeyboardInterrupt):
        # Graceful stop via SIGTERM/SIGINT; not a traceback-worthy failure.
        pass
    finally:
        try:
            lock.release()
        except Exception:  # pragma: no cover - release is best-effort on shutdown
            pass


async def _run_watcher(config: BasicMemoryConfig, project: str) -> None:
    """Assemble WatchService dependencies and run it, mirroring the MCP startup.

    Beyond watching, this replicates the MCP file-indexing startup recipe
    (``services.initialization.initialize_file_indexing``) for the constrained
    project: recover stuck note materializations, then start an incremental
    project index as a background task concurrent with the watch loop. Edits
    made while the watcher was down are therefore indexed on the next start
    rather than silently dropped. The background index task is cancelled on
    shutdown so it does not outlive the watcher.
    """
    # Deferred: basic_memory.db pulls SQLAlchemy + Alembic, which must not load
    # at CLI import time (#886), mirroring command_utils.run_with_cleanup.
    from basic_memory import db
    from basic_memory.index.local_project import LocalProjectIndexRuntimeFactory
    from basic_memory.index.local_runtime import LocalWatchEventIndexRuntimeFactory
    from basic_memory.index.watch_service import WatchService
    from basic_memory.models import Project
    from basic_memory.repository import ProjectRepository
    from basic_memory.services.initialization import (
        recover_project_materializations,
        run_initial_project_index,
    )

    _, session_maker = await db.get_or_create_db(
        db_path=config.database_path,
        db_type=db.DatabaseType.FILESYSTEM,
        config=config,
    )

    project_repository = ProjectRepository()

    # --- MCP startup recipe: resolve project, recover, index ----------------
    #
    # Faithful standalone replication of initialize_file_indexing's per-project
    # startup (services/initialization.py:275-348): recover stuck note writes,
    # then a concurrent background incremental index, so edits made while the
    # watcher was down are picked up on start rather than silently dropped.

    # Resolve the Project ORM row (the recipe needs the row, not just the name),
    # mirroring initialize_file_indexing's get_active_projects + name filter.
    async with db.scoped_session(session_maker) as session:
        active_projects = await project_repository.get_active_projects(session)
    project_row = next((p for p in active_projects if p.name == project), None)

    # Decide whether the startup index runs. Not-found → clear error (watch
    # only); cloud / not-locally-syncable → skip (no local files to scan),
    # mirroring initialize_file_indexing's is_locally_syncable guard.
    if project_row is None:
        logger.error(f"Project '{project}' not found in database; skipping startup index")
        index_project = None
    elif not config.is_locally_syncable(project_row.name, project_row.path):
        logger.info(f"Project '{project}' is not locally indexable; skipping startup index")
        index_project = None
    else:
        index_project = project_row

    # Recover runs to convergence before the scan (awaited); the index runs
    # concurrent with the watch loop (not a blocking pre-scan). read_cache is
    # omitted (None) — the CLI holds no host-owned semantic cache. index_task is
    # tracked so _request_stop can cancel it on shutdown (no leaked task).
    index_task: asyncio.Task[None] | None = None
    if index_project is not None:
        await recover_project_materializations(index_project, session_maker)
        project_index_runtime_factory = LocalProjectIndexRuntimeFactory()

        # Mirrors initialize_file_indexing's index_project_background: a failure
        # in the startup scan is logged (not a silent "Task exception was never
        # retrieved") without affecting the separate watch loop. CancelledError
        # is a BaseException, so it is not caught here and propagates for clean
        # SIGTERM shutdown (the task is cancelled in _request_stop).
        async def index_project_background(project: Project) -> None:
            try:
                await run_initial_project_index(
                    project,
                    runtime_factory=project_index_runtime_factory,
                )
            except Exception as e:  # pragma: no cover - defensive startup guard
                logger.error(f"Error in background project index for project {project.name}: {e}")

        index_task = asyncio.create_task(index_project_background(index_project))
        logger.info(f"Started background startup index for project: {project}")

    watch_service = WatchService(
        app_config=config,
        project_repository=project_repository,
        session_maker=session_maker,
        quiet=False,
        event_index_runtime_factory=LocalWatchEventIndexRuntimeFactory(
            index_embeddings=config.semantic_search_enabled,
        ),
        constrained_project=project,
    )

    # Translate SIGTERM into task cancellation so WatchService.run()'s finally
    # block writes a clean final status (running=False) before the process
    # exits; the OS lock auto-releases on death regardless. SIGINT is left to
    # asyncio.run's default handling (KeyboardInterrupt). add_signal_handler is
    # POSIX-only; `bm watch stop` (SIGTERM) is documented POSIX-only as well.
    task = asyncio.current_task()
    loop = asyncio.get_running_loop()

    def _request_stop() -> None:
        logger.info("Stop signal received; shutting down watcher")
        # Cancel the background startup index first so it does not outlive the
        # watcher (avoids "Task was destroyed but it is pending").
        if index_task is not None and not index_task.done():
            index_task.cancel()
        if task is not None:
            task.cancel()

    try:
        loop.add_signal_handler(signal.SIGTERM, _request_stop)
    except (NotImplementedError, RuntimeError):  # pragma: no cover - Windows / no loop signals
        pass

    await watch_service.run()


# --- stop ---------------------------------------------------------------------


@watch_app.command()
def stop(
    ctx: typer.Context,
    project: Annotated[
        Optional[str],
        typer.Option("--project", help="Project name to stop."),
    ] = None,
) -> None:
    """Stop a running watcher for a project."""
    project = _resolve_project(ctx, project)
    if not project:
        console.print("[red]--project is required.[/red]")
        raise typer.Exit(1)

    config = ConfigManager().config
    lock_path = watch_lock_path(config, project)

    # Only signal when the lock is genuinely held by a live process; a leftover
    # lock file with stale PID text must not terminate an unrelated process.
    if not _lock_held(lock_path):
        console.print(f"[green]No watcher is running for project '{project}'.[/green]")
        return

    pid = _read_pid(watch_pid_path(config, project))
    if pid is None:
        console.print(
            f"[yellow]Watcher lock for '{project}' is held but no PID was recorded; "
            "cannot stop automatically.[/yellow]"
        )
        raise typer.Exit(1)

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        # The holder died between the lock check and the signal.
        console.print(f"[green]No watcher is running for project '{project}'.[/green]")
        return

    console.print(f"[green]Stopped watcher (pid {pid}) for project '{project}'.[/green]")


# --- status -------------------------------------------------------------------


@watch_app.command()
def status(
    ctx: typer.Context,
    project: Annotated[
        Optional[str],
        typer.Option("--project", help="Project name to inspect."),
    ] = None,
) -> None:
    """Print the watcher status for a project."""
    project = _resolve_project(ctx, project)
    if not project:
        console.print("[red]--project is required.[/red]")
        raise typer.Exit(1)

    config = ConfigManager().config
    lock_path = watch_lock_path(config, project)

    if not _lock_held(lock_path):
        console.print(f"[green]No watcher is running for project '{project}'.[/green]")
        return

    status_path = config.data_dir_path / WATCH_STATUS_JSON
    if status_path.exists():
        console.print(f"[cyan]Watcher for '{project}' is running:[/cyan]")
        console.print(status_path.read_text())
    else:
        pid = _read_pid(watch_pid_path(config, project))
        pid_part = f" (pid {pid})" if pid is not None else ""
        console.print(
            f"[yellow]Watcher for '{project}' is running{pid_part} "
            "but no status JSON has been written yet.[/yellow]"
        )


# Register as `bm watch` (sub-app), matching the import-side-effect pattern used
# by the other command modules imported from cli/main.py.
app.add_typer(watch_app, name="watch")
