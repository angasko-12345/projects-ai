"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .agent_run import AgentRunStatus, GitRunMetadataCollector
from .artifacts import ArtifactError, ArtifactStore
from .config import AppConfig, _load_data, load_config, resolve_config_source
from .finalize import (
    WorktreeFinalization,
    finalize_for_outcome,
    implementation_passed,
    record_worktree_provenance,
    retry_merge_for_worktree,
)
from .git import GitError, GitWorktreeManager, Worktree
from .registry import AgentRegistry
from .logging import LogManager
from .persistence import DegradationRecorder, event_emitter
from .runner import AgentRunner
from .state import StateStore
from .verification import Verifier
from .verification_kernel import VerificationKernel
from .verification_model import VerificationReportStatus
from .workflow import WorkflowEngine, WorkflowResult, verdict_summary_for_task


# The merge rule lives in finalize.py so the CLI and the desktop client cannot
# drift apart. This alias remains for existing imports.
_implementation_passed = implementation_passed

logger = logging.getLogger(__name__)

# Sentinel for "no SIGINT handler was installed" (skipped wiring), distinct
# from any real prior handler (including signal.SIG_DFL / SIG_IGN).
_SIGINT_NOT_INSTALLED: object = object()


def _install_sigint_cancel(cancel_event: threading.Event) -> object:
    """Route SIGINT to ``cancel_event.set()``; return the prior handler.

    Main-thread only (``signal.signal`` raises ValueError elsewhere):
    off the main thread, or on any installation failure, wiring is skipped
    with a warning and the sentinel is returned so callers restore nothing.
    The handler only re-sets the event, so a second SIGINT is idempotent --
    deliberately no force-kill semantics: runtime/state cancellation plus
    Phase 3 recovery remain the path to a terminal persisted status.
    """
    if threading.current_thread() is not threading.main_thread():
        logger.warning("SIGINT cancellation wiring skipped: not on the main thread")
        return _SIGINT_NOT_INSTALLED

    def _handler(signum: int, frame: object) -> None:
        cancel_event.set()

    try:
        return signal.signal(signal.SIGINT, _handler)
    except (ValueError, OSError, RuntimeError) as error:
        logger.warning("SIGINT cancellation wiring unavailable: %s", error)
        return _SIGINT_NOT_INSTALLED


def _restore_sigint_cancel(prior: object) -> None:
    """Restore the handler returned by :func:`_install_sigint_cancel`."""
    if prior is _SIGINT_NOT_INSTALLED:
        return
    try:
        signal.signal(signal.SIGINT, prior)  # type: ignore[arg-type]
    except (ValueError, OSError, RuntimeError) as error:
        logger.warning("Failed to restore prior SIGINT handler: %s", error)


@dataclass(frozen=True)
class CliServices:
    """Every service ``main`` builds, as one injectable bundle.

    Production wiring comes from :func:`_build_services`; tests pass a
    bundle of fakes to ``main(argv, services=...)`` instead of reaching
    into module globals. This mirrors the constructor-injection seam
    ``WorkflowEngine`` exposes for its own collaborators: plain callables,
    no framework, production defaults when nothing is injected.

    The services are factories rather than ready instances because most of
    them depend on values resolved while dispatching (the repository root,
    the workflow file) and several commands must not construct services at
    all: ``agents`` runs no Git command and opens no store, and
    ``task``/``workflow`` validate their file before any state is opened.
    Calling the factories at exactly the points where the CLI used to
    construct the classes inline keeps the production stack - and the
    order it appears in, including which paths exist on disk after a
    failed command - unchanged. ``config`` is the one ready instance:
    every non-GUI command loads it up front from ``args.config``.
    """

    config: AppConfig
    state_store: Callable[..., StateStore] = StateStore
    log_manager: Callable[..., LogManager] = LogManager
    artifact_store: Callable[..., ArtifactStore] = ArtifactStore
    agent_registry: Callable[..., AgentRegistry] = AgentRegistry
    agent_runner: Callable[..., AgentRunner] = AgentRunner
    verifier: Callable[..., Verifier] = Verifier
    verification_kernel: Callable[..., VerificationKernel] = VerificationKernel
    workflow_engine: Callable[..., WorkflowEngine] = WorkflowEngine
    worktree_manager: Callable[..., GitWorktreeManager] = GitWorktreeManager
    finalize: Callable[..., WorktreeFinalization] = finalize_for_outcome
    record_provenance: Callable[..., bool] = record_worktree_provenance
    retry_merge: Callable[..., dict[str, object]] = retry_merge_for_worktree


def _build_services(args: argparse.Namespace) -> CliServices:
    """Construct the production service bundle for one parsed command line.

    ``main`` calls this when no bundle is injected, so this function is the
    single home of production wiring: anything argv-dependent a future
    command needs built belongs here. Today the config is the only
    argv-dependent dependency and every other factory is the real
    constructor bound as a default on :class:`CliServices`. Tests
    substitute the bundle wholesale through ``main(argv, services=...)``.
    """
    # U2 precedence: --config > <repo>/.agentops/config.yaml > user config >
    # bundled. The repository is the command's --cwd when it has one.
    source = resolve_config_source(args.config, getattr(args, "cwd", None) or Path.cwd())
    return CliServices(config=load_config(source.path))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentops", description="Local-first coding-agent orchestration"
    )
    parser.add_argument("--config", type=Path, help="Path to YAML configuration")
    parser.add_argument("--version", action="version", version=f"agentops {__version__}")
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("agents", help="Detect configured coding-agent CLIs")
    init = subcommands.add_parser(
        "init", help="Detect this repository's stack and write .agentops/config.yaml"
    )
    init.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Directory inside the target repository (default: current directory)",
    )
    init.add_argument(
        "--force", action="store_true", help="Overwrite an existing repository config"
    )
    init.add_argument(
        "--print",
        dest="print_only",
        action="store_true",
        help="Print the config that would be written; write nothing",
    )
    doctor = subcommands.add_parser(
        "doctor", help="Check agents, prompt transport, config, verification, and Git state"
    )
    doctor.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Directory inside the target repository (default: current directory)",
    )
    doctor.add_argument("--json", action="store_true", help="Emit a machine-readable report")
    doctor.add_argument(
        "--probe",
        action="store_true",
        help="Also run each found agent's version command (up to 15 s each)",
    )
    subcommands.add_parser("gui", help="Launch the AgentOps desktop client")
    subcommands.add_parser("status", help="Show persistent workflow status")
    run = subcommands.add_parser("run", help="Run one installed agent")
    run.add_argument("agent")
    run.add_argument("prompt")
    runs = subcommands.add_parser("runs", help="Inspect persisted agent runs")
    runs.add_argument("--workflow")
    runs.add_argument("--task")
    runs.add_argument("--status")
    runs.add_argument("--limit", type=int, default=20)
    runs.add_argument("--offset", type=int, default=0)
    task = subcommands.add_parser("task", help="Execute a high-level task workflow")
    task.add_argument("description")
    task.add_argument("--cwd", type=Path, default=Path.cwd())
    _add_nongit_confirmation_args(task)
    logs = subcommands.add_parser("logs", help="Inspect saved task and runner logs")
    logs.add_argument("--task")
    logs.add_argument("--tail", type=int, default=30)
    verify = subcommands.add_parser(
        "verify", help="Inspect persisted verification runs and reports"
    )
    verify.add_argument("--workflow")
    verify.add_argument("--run")
    verify.add_argument("--task")
    verify.add_argument("--limit", type=int, default=20)
    verify.add_argument("--offset", type=int, default=0)
    failures = subcommands.add_parser("failures", help="Inspect persisted failures")
    failures.add_argument("--workflow")
    failures.add_argument("--task")
    failures.add_argument("--category")
    failures.add_argument("--limit", type=int, default=20)
    failures.add_argument("--offset", type=int, default=0)
    merge = subcommands.add_parser(
        "retry-merge", help="Merge a preserved worktree left in limbo by an unverified workflow"
    )
    merge.add_argument("worktree", type=Path, help="Path to the preserved agentops/* worktree")
    merge.add_argument(
        "--directory",
        type=Path,
        default=Path.cwd(),
        help="Repository root (default: current directory)",
    )
    subcommands.add_parser(
        "recover", help="Recover interrupted agent runs, verification runs, and tasks"
    )
    events = subcommands.add_parser("events", help="Query the durable execution timeline")
    events.add_argument("--workflow")
    events.add_argument("--task")
    events.add_argument("--run")
    events.add_argument("--type")
    events.add_argument("--limit", type=int, default=20)
    events.add_argument("--offset", type=int, default=0)
    artifacts = subcommands.add_parser("artifacts", help="Inspect stored workflow artifacts")
    artifacts.add_argument("--workflow")
    artifacts.add_argument("--task")
    artifacts.add_argument("--kind")
    artifacts.add_argument("--show")
    artifacts.add_argument(
        "--orphans",
        action="store_true",
        help="list artifact files with no database record (read-only)",
    )
    artifacts.add_argument("--prune-keep", type=int, default=None)
    artifacts.add_argument("--limit", type=int, default=20)
    artifacts.add_argument("--offset", type=int, default=0)
    workflow = subcommands.add_parser("workflow", help="Execute a YAML workflow file")
    workflow.add_argument("file", type=Path)
    workflow.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Working directory of the target repository (defaults to cwd)",
    )
    _add_nongit_confirmation_args(workflow)
    copy_back = subcommands.add_parser(
        "copy-back",
        help="Preview (or with --yes, confirm) copying a READY non-Git sandbox back",
    )
    copy_back.add_argument(
        "--cwd",
        type=Path,
        default=Path.cwd(),
        help="Non-Git target directory holding .agentops/sandboxes.json (default: cwd)",
    )
    copy_back.add_argument(
        "--workflow",
        default=None,
        help="Workflow id whose sandbox to copy back (default: the only registered one)",
    )
    copy_back.add_argument(
        "--yes",
        action="store_true",
        help="Actually copy back; without it only the preview is printed",
    )
    return parser


def _add_nongit_confirmation_args(parser: argparse.ArgumentParser) -> None:
    """Non-Git sandbox confirmations for task/workflow (Git targets ignore them).

    ``--confirm-nongit`` answers the policy gate (scratch roots and the
    10 MiB / 500-file confirmation tier).  ``--copy-back`` authorises copying
    a READY sandbox's changes into the target when the run finishes.
    ``--yes`` is shorthand for both.  Without the relevant flag the run
    fails (policy) or preserves the sandbox awaiting ``agentops copy-back``
    (READY) -- nothing is ever copied back unconfirmed.
    """
    parser.add_argument(
        "--confirm-nongit",
        action="store_true",
        help="Confirm creating a non-Git sandbox for a policy-gated target",
    )
    parser.add_argument(
        "--copy-back",
        action="store_true",
        help="Confirm copying a READY non-Git sandbox's changes back to the target",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm both non-Git sandbox creation and copy-back",
    )


def _print_text(text: str) -> None:
    """Print agent output without crashing on consoles with narrow encodings.

    Windows consoles commonly use cp1252/cp437, while agent output may contain
    arbitrary Unicode. Fall back to encoding with replacement instead of
    raising UnicodeEncodeError after a successful run.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        sys.stdout.buffer.write((text + "\n").encode(encoding, errors="replace"))
        sys.stdout.buffer.flush()


def _resolve_state_base(
    directory: Path,
    worktree_manager: Callable[[], GitWorktreeManager] = GitWorktreeManager,
) -> Path:
    """Resolve the canonical repository root for state and worktree locations.

    Falls back to the given directory when it is not inside a Git repository,
    preserving the previous behaviour for non-Git usage (agents/run/logs).
    """
    try:
        return worktree_manager().repository_root(directory)
    except GitError:
        return directory


def _cmd_init(args: argparse.Namespace) -> int:
    """``agentops init``: write a repo-specific starter config (never clobbers)."""
    from .init_config import run_init

    manager = GitWorktreeManager()
    try:
        root = manager.repository_root(args.cwd)
    except GitError as error:
        print(f"ERROR: agentops init needs a Git repository: {error}")
        return 1
    result = run_init(root, force=args.force, dry_run=args.print_only)
    if args.print_only:
        _print_text(result.text.rstrip("\n"))
        return 0
    detection = result.detection
    print(f"Repository: {root}")
    print(f"Detected stack: {', '.join(detection.stacks) or 'none'}")
    for check in detection.checks:
        required = "required" if check.required else "optional"
        print(f"  check {check.name:<14} {' '.join(check.command)}  ({required}; {check.evidence})")
    if detection.placeholder:
        print(
            "  no test command detected: wrote a TODO placeholder check that fails until you replace it"
        )
    for note in detection.notes:
        print(f"  note: {note}")
    installed = ", ".join(result.installed_agents) or "none found on PATH"
    print(f"Installed agent CLIs: {installed}")
    if not result.written:
        print(f"ERROR: {result.message}")
        return 1
    # Keep .agentops/ (config, state, worktrees) out of the user's Git status
    # the same way task runs do, so the base stays clean for the merge gate.
    try:
        manager._exclude_agentops_state(root)
    except GitError as error:
        print(f"WARNING: {error}")
    print(result.message.capitalize())
    print("Next: agentops doctor")
    return 0


def _cmd_copy_back(args: argparse.Namespace) -> int:
    """``agentops copy-back``: preview, or with --yes confirm, a sandbox copy-back.

    Without ``--yes`` this prints the preview and exits 2 having copied
    nothing.  With ``--yes`` per-file conflicts are refused and reported
    (exit 1 when any file was refused, the rest still copied); the sandbox
    is removed only when nothing was refused.
    """
    from .workspace import (
        WorkspaceError,
        cleanup_sandbox,
        copy_back,
        find_sandbox,
        load_sandbox_registry,
        preview_copy_back,
    )

    target = Path(args.cwd)
    workflow_id = args.workflow
    if not workflow_id:
        records = load_sandbox_registry(target)
        candidates = [record for record in records if record.get("workflow_id")]
        if len(candidates) != 1:
            print(
                "ERROR: copy-back needs --workflow: "
                f"{len(candidates)} registered sandbox(es) under {target}/.agentops"
            )
            return 2
        workflow_id = str(candidates[0]["workflow_id"])
    sandbox = find_sandbox(target, workflow_id)
    if sandbox is None:
        print(f"ERROR: no registered sandbox for workflow {workflow_id} under {target}")
        return 2
    try:
        preview = preview_copy_back(sandbox)
    except WorkspaceError as error:
        print(f"ERROR: {error}")
        return 1
    if not args.yes:
        print(
            f"Copy-back confirmation required for workflow {workflow_id}: "
            f"{len(preview.entries)} changed file(s) in {sandbox.path} "
            f"would be copied into {target}."
        )
        for entry in preview.entries:
            print(f"  {entry.kind:<9} {entry.path}")
        print("Re-run with --yes to copy these files back.")
        return 2
    outcome = copy_back(sandbox, confirmed=True)
    for relpath in outcome.copied:
        print(f"copied {relpath}")
    for relpath in outcome.deleted:
        print(f"deleted {relpath}")
    for refusal in outcome.refused:
        print(f"REFUSED {refusal.path}: {refusal.reason}")
    if outcome.refused:
        print(f"Sandbox preserved at {sandbox.path} for inspection (some files refused).")
        return 1
    cleanup_sandbox(sandbox)
    print(f"copied back {len(outcome.copied)} file(s), deleted {len(outcome.deleted)} file(s)")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    """``agentops doctor``: read-only readiness report; exit 1 on any blocker."""
    import json

    from .doctor import run_doctor

    report = run_doctor(args.cwd, args.config, probe=args.probe)
    if args.json:
        print(json.dumps(report.to_json(), indent=2))
    else:
        _print_text(report.render_text())
    return 0 if report.ok else 1


def main(argv: list[str] | None = None, services: CliServices | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "gui":
        try:
            from .gui import main as launch_gui
        except ImportError as error:
            print(f"ERROR: GUI dependencies are unavailable: {error}")
            return 1
        try:
            launch_gui(args.config)
        except Exception as error:
            print(f"ERROR: {error}")
            return 1
        return 0
    if args.command == "init":
        return _cmd_init(args)
    if args.command == "doctor":
        return _cmd_doctor(args)
    if args.command == "copy-back":
        return _cmd_copy_back(args)
    try:
        # The injected bundle is used as-is; only an absent one gets the
        # production wiring, so a test that passes fakes never touches the
        # real constructors.
        services = _build_services(args) if services is None else services
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}")
        return 2
    config = services.config
    if args.command == "agents":
        for name, agent in services.agent_registry(config).detect().items():
            # `ONLINE` previously meant only "the executable is on PATH", which
            # reported agents as selectable that could not run (dead proxy,
            # exhausted quota). Report the health state and the reason instead.
            detail = f"  ({agent.health_detail})" if agent.health_detail else ""
            print(f"{name:<14} {agent.status:<10} {detail}")
        return 0
    command_base = getattr(args, "cwd", None) or Path.cwd()
    workspace_mode = "git"
    workspace_target = Path(command_base)
    workspace_decision = None
    if args.command in ("task", "workflow"):
        # Worktrees require a Git repository, so resolve the canonical root
        # up front: state, logs, and worktree then share one location, and a
        # non-repository directory fails fast without stray .agentops files.
        # A directory outside any Git repository instead enters non-Git
        # sandbox mode: the policy gate runs here (before any state exists)
        # and state lives at <target>/.agentops.  A directory the filesystem
        # walk calls Git but the manager cannot resolve keeps the old error.
        try:
            state_root = services.worktree_manager().repository_root(command_base) / ".agentops"
        except GitError as error:
            from .workspace import (
                WorkspaceMode,
                WorkspacePolicyError,
                check_workspace_policy,
                resolve_workspace_mode,
            )

            resolution = resolve_workspace_mode(command_base)
            if resolution.mode is WorkspaceMode.GIT:
                print(f"ERROR: {error}")
                return 1
            workspace_mode = "nongit"
            workspace_target = resolution.target
            confirmed = bool(getattr(args, "yes", False) or getattr(args, "confirm_nongit", False))
            try:
                workspace_decision = check_workspace_policy(workspace_target, confirmed=confirmed)
            except WorkspacePolicyError as policy_error:
                print(f"ERROR: {policy_error}")
                return 1
            except OSError as policy_error:
                print(f"ERROR: {policy_error}")
                return 1
            state_root = workspace_target / ".agentops"
    else:
        state_root = _resolve_state_base(command_base, services.worktree_manager) / ".agentops"
    logs = services.log_manager(state_root / "logs")
    if args.command == "status":
        state = services.state_store(state_root / "state.sqlite")
        try:
            workflow = state.latest_workflow()
            if workflow is None:
                print("No persisted workflows.")
            else:
                print(f"{workflow.id}  {workflow.status.value}  {workflow.description}")
                for task in state.list_tasks(workflow.id):
                    print(f"  {task.status:<8} {task.role:<16} {task.description}")
                    try:
                        summary = verdict_summary_for_task(task)
                    except Exception:
                        summary = None
                    if summary is not None:
                        blocking = "; ".join(str(item) for item in summary["blocking"][:3])
                        extra = f" blocking=[{blocking}]" if blocking else ""
                        print(f"  {'':<8} {'verdict':<16} {summary['verdict']}{extra}")
                for run in state.list_agent_runs(workflow.id, limit=50):
                    print(
                        f"  run {run.status.value:<10} {run.agent or '<no-agent>':<14} "
                        f"task={run.task_id or '-'} attempt={run.attempt}"
                    )
                for verification in state.list_verification_runs(workflow.id, limit=20):
                    print(
                        f"  verification {verification.overall_status or verification.status.value:<10} "
                        f"{verification.profile_name:<14} task={verification.task_id or '-'}"
                    )
                for failure in state.list_failures(workflow.id, limit=10):
                    print(
                        f"  failure {failure.category.value:<20} {failure.recommended_action.value:<22} "
                        f"task={failure.task_id or '-'} retryable={failure.retryable}"
                    )
                ref = state.get_worktree_ref(workflow.id)
                if ref is not None:
                    print(
                        f"  worktree {ref.branch} base={ref.base_branch}@{ref.base_commit[:12]} path={ref.path}"
                    )
                # Read-only detector: warn, never recover implicitly here.
                interrupted = state.count_interrupted_work()
                interrupted_total = (
                    interrupted["agent_runs"]
                    + interrupted["verification_runs"]
                    + interrupted["tasks"]
                )
                if interrupted_total:
                    print(
                        f"WARNING: interrupted work detected "
                        f"(agent_runs={interrupted['agent_runs']} "
                        f"verification_runs={interrupted['verification_runs']} "
                        f"tasks={interrupted['tasks']} "
                        f"workflows={interrupted['workflows']}). "
                        f"Run `agentops recover` to mark it failed or blocked."
                    )
        finally:
            state.close()
        return 0
    if args.command == "run":
        registry = services.agent_registry(config)
        state = services.state_store(state_root / "state.sqlite")
        try:
            agent = registry.get(args.agent)
            observer = state.agent_run_observer()
            runner = services.agent_runner(
                logs,
                config.pass_env_names,
                config.pass_env_prefixes,
                run_observer=observer,
                systemd_run_enabled=config.systemd_run_enabled,
            )
            cancel_event = threading.Event()
            sigint_prior = _install_sigint_cancel(cancel_event)
            try:
                result = asyncio.run(
                    runner.run_agent(agent, args.prompt, Path.cwd(), cancel_event=cancel_event)
                )
            finally:
                _restore_sigint_cancel(sigint_prior)
        except (KeyError, RuntimeError, OSError) as error:
            print(f"ERROR: {error}")
            return 1
        finally:
            state.close()
        print(
            f"[{result.agent}] {'PASSED' if result.succeeded else 'FAILED'} ({result.duration_seconds:.1f}s)"
        )
        if result.run_id is not None:
            print(f"run: {result.run_id}")
        print(f"log: {result.log_path}")
        if result.stdout:
            _print_text(result.stdout.rstrip())
        if result.stderr:
            _print_text(result.stderr.rstrip())
        return 0 if result.succeeded else 1
    if args.command == "logs":
        for path in logs.list_logs(args.task)[: args.tail]:
            print(path)
        return 0
    if args.command == "runs":
        state = services.state_store(state_root / "state.sqlite")
        try:
            try:
                status = AgentRunStatus(args.status) if args.status else None
                runs = state.list_agent_runs(
                    args.workflow, args.task, status, args.limit, args.offset
                )
            except ValueError as error:
                print(f"ERROR: {error}")
                return 2
            if not runs:
                print("No persisted agent runs.")
            for run in runs:
                duration = (
                    f"{run.duration_seconds:.1f}s" if run.duration_seconds is not None else "-"
                )
                print(
                    f"{run.id}  {run.status.value}  {run.agent or '<no-agent>'}  "
                    f"task={run.task_id or '-'} attempt={run.attempt} "
                    f"exit={run.exit_code} duration={duration}"
                )
        finally:
            state.close()
        return 0
    if args.command == "verify":
        state = services.state_store(state_root / "state.sqlite")
        try:
            if args.run:
                run = state.get_verification_run(args.run)
                report = state.get_verification_report_by_run(args.run)
                print(
                    f"{run.id}  {report.overall_status.value}  profile={run.profile_name}  "
                    f"passed={report.passed_checks}/{report.total_checks}  "
                    f"failed={report.failed_checks} skipped={report.skipped_checks}  "
                    f"required_failures={report.required_failures}"
                )
                for check in state.list_verification_checks(args.run):
                    print(
                        f"  {check.status.value:<10} {check.name:<24} "
                        f"{check.check_class.value:<12} exit={check.exit_code}  "
                        f"required={check.required} reason={check.failure_reason or '-'}"
                    )
            else:
                runs = state.list_verification_runs(
                    args.workflow, args.task, limit=args.limit, offset=args.offset
                )
                if not runs:
                    print("No persisted verification runs.")
                for run in runs:
                    overall = run.overall_status.value if run.overall_status else run.status.value
                    print(
                        f"{run.id}  {overall}  profile={run.profile_name}  "
                        f"task={run.task_id or '-'} passed={run.passed_checks}/{run.total_checks}  "
                        f"skipped={run.skipped_checks}  "
                        f"required_failures={run.required_failures}"
                    )
                    if run.skipped_checks:
                        # A skipped check is an ABSENT signal, not a pass. Say so
                        # here rather than letting the count speak for itself,
                        # and point at the detail view.
                        print(
                            f"  ^ {run.skipped_checks} check(s) did not run. "
                            f"This run is UNVERIFIED, not verified-and-fine. "
                            f"Run `agentops verify --run {run.id}` for per-check reasons."
                        )
        except (KeyError, ValueError) as error:
            print(f"ERROR: {error}")
            return 2
        finally:
            state.close()
        return 0
    if args.command == "events":
        state = services.state_store(state_root / "state.sqlite")
        try:
            found = state.query_events(
                args.workflow, args.task, args.run, args.type, args.limit, args.offset
            )
            if not found:
                print("No timeline events.")
            for event in found:
                print(
                    f"{event.timestamp}  {event.type.value:<24} {event.severity.value:<8} "
                    f"workflow={event.workflow_id or '-'} task={event.task_id or '-'} "
                    f"run={event.agent_run_id or '-'} {event.message or ''}"
                )
        finally:
            state.close()
        return 0
    if args.command == "artifacts":
        state = services.state_store(state_root / "state.sqlite")
        try:
            store = services.artifact_store(state_root / "artifacts")
            if args.show:
                artifact = state.get_artifact(args.show)
                if artifact is None:
                    print(f"ERROR: unknown artifact {args.show}")
                    return 2
                try:
                    _print_text(store.read_text(artifact))
                except (ArtifactError, OSError) as error:
                    print(f"ERROR: {error}")
                    return 2
                return 0
            if args.orphans:
                # Read all metadata rows in bounded pages. The scan is
                # intentionally read-only: orphan files can be crash residue,
                # and age alone is not enough to prove deletion is safe.
                known: set[str] = set()
                offset = 0
                while True:
                    page = state.list_artifacts(limit=1000, offset=offset)
                    known.update(item.rel_path for item in page)
                    if len(page) < 1000:
                        break
                    offset += len(page)
                orphans = store.find_orphans(known)
                if not orphans:
                    print("No orphaned artifact files.")
                else:
                    print(f"Found {len(orphans)} orphaned artifact file(s) (not deleted):")
                    for rel_path in orphans:
                        print(rel_path)
                    print("Review these paths before removing files; this command is read-only.")
                return 0
            found = state.list_artifacts(
                args.workflow, args.task, args.kind, args.limit, args.offset
            )
            if args.prune_keep is not None:
                deleted = store.prune(found, keep_last_n=args.prune_keep)
                for artifact_id in deleted:
                    state.delete_artifact_record(artifact_id)
                print(f"Pruned {len(deleted)} artifact(s).")
                return 0
            if not found:
                print("No stored artifacts.")
            for artifact in found:
                print(
                    f"{artifact.id}  {artifact.kind.value:<20} {artifact.name:<28} "
                    f"{artifact.size_bytes}B sha256={artifact.sha256[:12]} "
                    f"workflow={artifact.workflow_id or '-'}"
                )
        finally:
            state.close()
        return 0
    if args.command == "failures":
        state = services.state_store(state_root / "state.sqlite")
        try:
            try:
                failures = state.list_failures(
                    args.workflow, args.task, args.category, args.limit, args.offset
                )
            except ValueError as error:
                print(f"ERROR: {error}")
                return 2
            if not failures:
                print("No persisted failures.")
            for failure in failures:
                print(
                    f"{failure.id}  {failure.category.value}  {failure.severity.value}  "
                    f"action={failure.recommended_action.value}  task={failure.task_id or '-'}  "
                    f"retryable={failure.retryable} repairable={failure.repairable}  "
                    f"recovery={failure.recovery_state.value if failure.recovery_state else '-'}"
                )
        finally:
            state.close()
        return 0
    if args.command == "retry-merge":
        # The exit from limbo. A workflow that was not READY has its work
        # committed on the agentops/* branch and its worktree preserved; this
        # is how an operator merges that work once verification is unblocked.
        # Deliberately does not re-run the READY contract -- a person is
        # deciding now, and the originating workflow may be gone from state.
        root = _resolve_state_base(args.directory, services.worktree_manager)
        manager = services.worktree_manager()
        state = services.state_store(state_root / "state.sqlite")
        try:
            outcome = services.retry_merge(manager, state, root, args.worktree)
        except GitError as error:
            print(f"ERROR: {error}")
            return 1
        finally:
            state.close()
        print(f"merged {outcome['branch']} into {outcome['base_branch']}")
        if not outcome.get("used_stored_provenance"):
            print(
                "WARNING: no stored provenance for this worktree; merged "
                "against the current HEAD of the base branch."
            )
        return 0
    if args.command == "recover":
        state = services.state_store(state_root / "state.sqlite")
        try:
            # Recovery classification (Failure rows) lives in the engine so
            # the CLI and the GUI share one sequencing and one idempotency
            # key; the state passes alone would mint no Failure rows.
            registry = services.agent_registry(config)
            runner = services.agent_runner(
                logs,
                config.pass_env_names,
                config.pass_env_prefixes,
                run_observer=state.agent_run_observer(),
                metadata_collector=GitRunMetadataCollector(),
                systemd_run_enabled=config.systemd_run_enabled,
            )
            verifier = services.verifier(
                config.verification_commands,
                pass_env_names=config.pass_env_names,
                pass_env_prefixes=config.pass_env_prefixes,
            )
            engine = services.workflow_engine(
                config,
                state,
                registry,
                runner,
                verifier,
                run_observer=state.agent_run_observer(),
                metadata_collector=GitRunMetadataCollector(),
            )
            summary = engine.recover_incomplete()
            print(
                f"Recovered agent_runs={summary['agent_runs']} "
                f"verification_runs={summary['verification_runs']} "
                f"workflows={summary['workflows']} tasks={summary['tasks']} "
                f"failures_created={summary['failures_created']}. "
                "Interrupted work is marked failed or blocked "
                "(never success without evidence); worktrees preserved."
            )
        finally:
            state.close()
        return 0
    try:
        definition = None if args.command == "task" else _load_data(args.file)
        description = args.description if args.command == "task" else definition.get("description")
    except (OSError, ValueError, AttributeError) as error:
        print(f"ERROR: invalid workflow file: {error}")
        return 2
    if not isinstance(description, str) or not description.strip():
        print("ERROR: workflow file requires a string 'description'.")
        return 2
    state = services.state_store(state_root / "state.sqlite")
    registry = services.agent_registry(config)
    run_observer = state.agent_run_observer()
    runner = services.agent_runner(
        logs,
        config.pass_env_names,
        config.pass_env_prefixes,
        run_observer=run_observer,
        metadata_collector=GitRunMetadataCollector(),
        systemd_run_enabled=config.systemd_run_enabled,
    )
    verifier = services.verifier(
        config.verification_commands,
        pass_env_names=config.pass_env_names,
        pass_env_prefixes=config.pass_env_prefixes,
        systemd_run_enabled=config.systemd_run_enabled,
    )
    verification_kernel = services.verification_kernel(
        profiles=config.verification_profiles,
        default_profile=config.default_verification_profile,
        legacy_commands=config.verification_commands,
        pass_env_names=config.pass_env_names,
        pass_env_prefixes=config.pass_env_prefixes,
        logs=logs,
        state=state,
        systemd_run_enabled=config.systemd_run_enabled,
    )
    engine = services.workflow_engine(
        config,
        state,
        registry,
        runner,
        verifier,
        run_observer=run_observer,
        metadata_collector=GitRunMetadataCollector(),
        verification_kernel=verification_kernel,
    )
    manager = services.worktree_manager()
    worktree = None
    sandbox = None
    sandbox_pending_copy_back = False
    sandbox_copied_back = False
    sandbox_refused: tuple[object, ...] = ()
    remove_worktree = False
    # SIGINT -> cooperative cancel for this executing command only.  The
    # prior handler is restored in the finally below on every exit path
    # (normal, cancel, exception, early return), so embedding callers and
    # tests are never left with our handler installed.
    cancel_event = threading.Event()
    sigint_prior = _install_sigint_cancel(cancel_event)
    try:
        specifications = None
        if definition and definition.get("tasks"):
            specifications = definition["tasks"]
            if not isinstance(specifications, list) or not all(
                isinstance(item, dict) for item in specifications
            ):
                print("ERROR: workflow 'tasks' must be a list of mappings.")
                return 2
            try:
                engine.validate_workflow_specifications(specifications)
            except ValueError as error:
                print(f"ERROR: invalid workflow tasks: {error}")
                return 2
        if workspace_mode == "nongit":
            from .workspace import create_sandbox, register_sandbox_workflow

            sandbox = create_sandbox(
                workspace_target,
                confirmed=True,
                estimate=workspace_decision.estimate if workspace_decision else None,
            )
            worktree = Worktree(
                workspace_target,
                sandbox.path,
                sandbox.branch,
                sandbox.branch,
                sandbox.base_commit,
            )
        else:
            worktree = manager.create(args.cwd, description)
        if specifications is not None:
            workflow_id, _ = engine.create_workflow(description, specifications)
            if sandbox is not None:
                from .workspace import register_sandbox_workflow

                register_sandbox_workflow(sandbox, workflow_id)
            asyncio.run(engine.execute(workflow_id, worktree.path, cancel_event))
            # Custom DAGs get the same READY contract as the standard flow:
            # passed+verified verification, a passed review, and evidence.
            readiness = engine.workflow_readiness(workflow_id)
            result = WorkflowResult(workflow_id, readiness.ready, readiness.summary())
        else:
            result = asyncio.run(
                engine.run_high_level(description, worktree.path, cancel_event=cancel_event)
            )
        workflow_id = result.workflow_id
        # Phase 3: persist provenance so retry/merge validate against the
        # stored base even after restart (never memory-only).
        services.record_provenance(
            state,
            worktree,
            workflow_id,
            DegradationRecorder(emit=event_emitter(state.record_typed_event)),
        )
        if sandbox is not None:
            from .workspace import register_sandbox_workflow

            register_sandbox_workflow(sandbox, workflow_id)
        finalization = WorktreeFinalization(changed=False, merged=False, conflict_error=None)
        # One authoritative rule, shared with the desktop client:
        # READY merges; not READY commits and PRESERVES the worktree. Unverified
        # work is neither thrown away nor merged -- it waits for
        # `agentops retry-merge`.
        #
        # The previous gate was `result.ready or implementation_passed`, which
        # could not tell a FAILED verification from an UNVERIFIED one, so both
        # a demonstrated failure and a merely-unproven change merged. That is
        # the merge-gate half of the same semantic-collapse bug that
        # `UNVERIFIED` was introduced to prevent one layer up.
        changed = False
        merged = False
        if sandbox is not None:
            # Non-Git finalize mirrors the controller: checkpoint-commit in
            # the sandbox only, never merge.  READY without --copy-back
            # preserves the sandbox awaiting `agentops copy-back --yes`.
            if result.ready or _implementation_passed(state, workflow_id):
                changed = manager.commit_changes(worktree, f"agentops: {description}")
                if result.ready:
                    confirm_copy_back = bool(
                        getattr(args, "yes", False) or getattr(args, "copy_back", False)
                    )
                    if confirm_copy_back:
                        from .workspace import copy_back

                        outcome = copy_back(sandbox, confirmed=True)
                        sandbox_copied_back = True
                        sandbox_refused = outcome.refused
                        changed = bool(outcome.copied or outcome.deleted)
                    else:
                        sandbox_pending_copy_back = True
        elif result.ready or _implementation_passed(state, workflow_id):
            finalization = services.finalize(
                manager,
                state,
                worktree,
                description,
                workflow_id,
                config.max_attempts,
                ready=result.ready,
            )
            if finalization.conflict_error is not None:
                print(f"CONFLICT: {finalization.conflict_error}")
                print(
                    "A persisted conflict-resolution task was created; the worktree is preserved."
                )
                return 1
            changed = finalization.changed
            merged = finalization.merged
        remove_worktree = result.ready
        print(f"RESULT: {result.summary}")
        print(f"workflow: {result.workflow_id}")
        # Surface unresolved verification in the run summary itself. A user
        # reading only this output must be able to tell "verified and passing"
        # from "we could not obtain applicable evidence".
        for run in state.list_verification_runs(workflow_id):
            try:
                report = state.get_verification_report_by_run(run.id)
            except (KeyError, ValueError):
                continue
            if (
                report.skipped_checks
                and report.overall_status is not VerificationReportStatus.PASSED
            ):
                print(
                    f"verification {report.overall_status.value}: "
                    f"{report.skipped_checks} of {report.total_checks} check(s) SKIPPED "
                    f"-- no evidence was gathered for them, so this is UNVERIFIED "
                    f"rather than verified. `agentops verify --run {run.id}` "
                    f"lists each reason."
                )
        if sandbox is not None and sandbox_copied_back:
            print("copied sandbox changes back to the target")
            for refusal in sandbox_refused:
                print(
                    f"REFUSED {getattr(refusal, 'path', refusal)}: "
                    f"{getattr(refusal, 'reason', 'target changed since snapshot')}"
                )
        elif sandbox is not None and sandbox_pending_copy_back:
            print(
                "READY: sandbox preserved awaiting copy-back confirmation at "
                f"{sandbox.path} (run `agentops copy-back --workflow {workflow_id} --yes`)"
            )
        elif merged:
            print("merged worktree changes")
        elif changed:
            # Limbo: committed to the agentops branch, deliberately not merged.
            print("work committed but NOT merged (workflow not READY)")
        else:
            print("no worktree changes")
    except Exception as error:
        print(f"ERROR: {error}")
        return 1
    finally:
        _restore_sigint_cancel(sigint_prior)
        if sandbox is not None:
            if sandbox_pending_copy_back:
                print(f"Sandbox preserved at {sandbox.path} awaiting copy-back confirmation.")
            elif sandbox_copied_back and sandbox_refused:
                print(f"Sandbox preserved at {sandbox.path} for inspection (files refused).")
            else:
                from .workspace import cleanup_sandbox

                cleanup_sandbox(sandbox)
        elif worktree is not None and remove_worktree:
            try:
                manager.remove(worktree)
            except GitError as error:
                print(f"Worktree preserved at {worktree.path}: {error}")
        elif worktree is not None:
            print(f"Worktree preserved at {worktree.path} for inspection or repair.")
        state.close()
    # Every other dispatch path returns an exit code; the
    # task/workflow tail is the only one that can fall through
    # its try/finally, so close main() with the success code
    # it otherwise omitted (sys.exit(None) already exited 0,
    # so the console script is unchanged).
    return 0
