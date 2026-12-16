"""Unified game player: ``python -m agent.uga play --url <game-or-file>``
or ``python -m agent.uga play --window <desktop-window-title>``.

``play`` runs Step 0 (playfield, tempo, controls) and routes to the Tier 1
slow planner for turn-based targets or to a Tier 2 fast-policy skill for
real-time ones. ``record`` wraps the human demonstration recorder, and
``skills`` manages the local checkpoint registry. The legacy per-component
CLIs (``main.py``, ``agent.web_game_agent``, ``agent.chess_planner``,
``agent.fast_policy`` and ``environment.human_recorder``) are unchanged.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

from environment.browser_env import (
    DEFAULT_DOM_EXTRACTOR,
    BrowserGameEnv,
    BrowserUnavailableError,
    KeyAction,
    Observation,
)
from environment.desktop_env import (
    DesktopGameEnv,
    DesktopStateError,
    DesktopUnavailableError,
    ForegroundLostError,
)
from environment.game_env import GameEnv
from environment.onboarding import OnboardingReport, onboard

from .chess_planner import (
    DEFAULT_TIMEOUT_S,
    resolve_api_base,
    resolve_api_key,
    resolve_model_name,
)
from .desktop_agent import desktop_context, desktop_encoder, desktop_fallback
from .skills import (
    DEFAULT_REGISTRY_PATH,
    SkillEntry,
    load_registry,
    match_skill,
    register_skill,
    remove_skill,
)
from .slow_planner import MoveModelError, SlowPlannerAgent
from .web_game_agent import (
    HeuristicMoveModel,
    MultimodalMoveModel,
    TurnMemory,
    build_multimodal_model,
    web_context,
    web_encoder,
    web_fallback,
)


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive int, got {value!r}")
    return number


def _non_negative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError(f"must be a non-negative int, got {value!r}")
    return number


def _positive_float(value: str) -> float:
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError(f"must be a positive number, got {value!r}")
    return number


def _viewport(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)\s*[x,]\s*(\d+)", value.strip(), re.IGNORECASE)
    if match is None:
        raise argparse.ArgumentTypeError(f"viewport must be WxH, got {value!r}")
    width, height = int(match.group(1)), int(match.group(2))
    if width <= 0 or height <= 0:
        raise argparse.ArgumentTypeError(f"viewport must be positive, got {value!r}")
    return (width, height)


def normalize_url(value: str) -> str:
    """Accept an http(s)/file URL, an existing local file, or a bare domain."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("url must be a non-empty string")
    value = value.strip()
    if value.startswith(("http://", "https://", "file://", "about:", "data:")):
        return value
    path = Path(value).expanduser()
    if path.is_file():
        return path.resolve().as_uri()
    if path.suffix.lower() in (".html", ".htm") or path.is_dir():
        raise FileNotFoundError(f"local game file not found: {path}")
    if re.match(r"^[\w.-]+\.[a-z]{2,}(?:[/:?#]|$)", value, re.IGNORECASE):
        return "https://" + value
    return value


def _model_from_args(args):
    api_base = resolve_api_base(args.api_base)
    model_name = resolve_model_name(args.model)
    api_key = resolve_api_key(args.api_key, api_base)
    try:
        model = build_multimodal_model(
            api_base,
            model_name,
            api_key,
            args.timeout,
            include_image=args.image,
        )
    except ValueError as exc:
        raise SystemExit(f"model configuration error: {exc}") from exc
    if model is not None:
        host = urlsplit(model.api_base).netloc or model.api_base
        print(f"model: {model.model} @ {host} timeout={args.timeout:g}s")
    return model


def _vlm_control_hint(model, obs: Observation, desktop: bool = False) -> str | None:
    if not isinstance(model, MultimodalMoveModel):
        return None
    obs_url = getattr(obs, "url", "")
    if desktop or (isinstance(obs_url, str) and obs_url.startswith("window:")):
        frame_size = "unknown"
        if obs.frame is not None:
            height, width = obs.frame.shape[:2]
            frame_size = f"{width}x{height}"
        prompt = (
            "Onboard an unknown desktop game window. Reply with one JSON object only: "
            '{"family": "keys|canvas_grid", '
            '"keys": ["ArrowLeft", "ArrowRight"]}. '
            "Use keys for arrow/WASD/space keyboard games, canvas_grid for clicking "
            "points in the window. "
            "Judge from the screenshot only. "
            f"Window: {obs_url}. Frame size: {frame_size}."
        )
    else:
        dom = obs.dom_state if isinstance(obs.dom_state, Mapping) else {}
        prompt = (
            "Onboard an unknown browser game. Reply with one JSON object only: "
            '{"family": "keys|dom_clicks|canvas_grid", "keys": ["ArrowLeft", "ArrowRight"]}. '
            "Use keys for arrow/WASD/space keyboard games, dom_clicks for buttons and links, "
            "canvas_grid for clicking cells on a canvas. "
            f"Title: {dom.get('title', '')}. Visible text: {str(dom.get('text') or '')[:800]}. "
            f"Canvases: {dom.get('canvases') or []}. "
            f"Clickable elements: {len(dom.get('elements') or [])}."
        )
    try:
        return model.describe_controls(prompt, obs.frame)
    except MoveModelError as exc:
        print(f"VLM control probe failed ({exc.reason}); using heuristics", file=sys.stderr)
        return None


def _print_onboarding(report: OnboardingReport) -> None:
    if report.playfield is None:
        print("playfield: full viewport (no game-like area found)")
    else:
        left, top, width, height = report.playfield.bbox
        print(
            f"playfield: {report.playfield.selector} "
            f"<{report.playfield.tag}> [{left:.0f},{top:.0f} {width:.0f}x{height:.0f}]"
        )
    print(f"focus: {report.focus_mode} (focused={report.focused})")
    deltas = ", ".join(f"{delta:.2f}" for delta in report.tempo.deltas)
    print(
        f"tempo: {report.tempo.tempo} "
        f"({report.tempo.window_ms} ms NOOP, deltas=[{deltas}], source={report.tempo.source})"
    )
    keys = " ".join(report.controls.keys) or "-"
    print(
        f"controls: {report.controls.family.value} keys=[{keys}] "
        f"grid={report.controls.canvas_grid} ({report.controls.reason})"
    )
    for note in report.notes:
        print(f"note: {note}")


def _console_safe(text: str) -> str:
    """Drop characters the current console encoding cannot represent."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        return text.encode(encoding, errors="replace").decode(encoding, errors="replace")
    except LookupError:
        return text.encode("ascii", errors="replace").decode("ascii")


def _hud_text(values: Mapping[str, float]) -> str:
    if not values:
        return "-"
    return ", ".join(
        f"{_console_safe(str(key))}={float(value):+g}" for key, value in values.items()
    )


def _page_excerpt(obs: Observation) -> str:
    dom = obs.dom_state
    text = dom.get("text") if isinstance(dom, Mapping) else None
    if not isinstance(text, str):
        return ""
    return _console_safe(" ".join(text.split())[:80])


def _run_tier1(
    env: GameEnv,
    obs: Observation,
    args,
    model,
    planner=web_context,
    encoder=web_encoder,
    fallback=web_fallback,
    *,
    label: str = "Tier 1",
) -> int:
    memory = TurnMemory()
    agent = SlowPlannerAgent(
        planner=lambda observation: planner(observation, memory=memory),
        encoder=encoder,
        model=model if model is not None else HeuristicMoveModel(),
        fallback=fallback,
        max_retries=args.max_retries,
        seed=args.seed,
    )
    memory.reset(obs)
    for step in range(1, args.steps + 1):
        action = agent.act(obs)
        trace = agent.last_trace
        token = trace.token if trace is not None else "?"
        source = trace.source if trace is not None else "?"
        if trace is not None and trace.fallback_reason:
            source = f"fallback: {trace.fallback_reason}"
        obs = env.step(action)
        record = memory.record(token, obs)
        print(
            f"{step:03d} [{label}] {token} ({source}) changed={record.changed} "
            f"hud:{_hud_text(record.hud_deltas)} {_page_excerpt(obs)}".rstrip()
        )
    return 0


def _run_tier2(env: BrowserGameEnv, obs: Observation, skill: SkillEntry, args) -> int:
    from .fast_policy import FastPolicyAgent

    action_map = skill.action_map
    decoder = None
    if action_map:

        def decoder(index: int) -> KeyAction:
            if not 0 <= index < len(action_map):
                raise ValueError(
                    f"action index {index} outside {skill.name!r}'s {len(action_map)} actions"
                )
            return KeyAction(keys=action_map[index])

    try:
        agent = FastPolicyAgent.from_checkpoint(skill.checkpoint_path, action_decoder=decoder)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"cannot load Tier 2 skill {skill.name!r}: {exc}", file=sys.stderr)
        return 2
    agent.reset()
    for step in range(1, args.steps + 1):
        action = agent.act(obs)
        obs = env.step(action)
        inference = (
            f"{agent.last_inference_ms:.1f}ms" if agent.last_inference_ms is not None else "-"
        )
        print(
            f"{step:03d} [Tier 2:{skill.name}] keys={action.keys} inference={inference} "
            f"{_page_excerpt(obs)}".rstrip()
        )
    return 0


def cmd_play(args) -> int:
    is_desktop = getattr(args, "window", None) is not None
    window = getattr(args, "window", None)
    url = None
    if not is_desktop:
        try:
            url = normalize_url(args.url)
        except (ValueError, FileNotFoundError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    model = _model_from_args(args)
    settle_ms = getattr(args, "settle_ms", 0)
    try:
        if is_desktop:
            env = DesktopGameEnv(
                window,
                settle_ms=settle_ms,
                reset_settle_ms=settle_ms,
                refocus=getattr(args, "refocus", False),
            )
        else:
            env = BrowserGameEnv(
                url,
                viewport=args.viewport,
                selector=None,
                capture_pixels=True,
                capture_dom=True,
                dom_extractor=DEFAULT_DOM_EXTRACTOR,
                headless=not args.headed,
                channel=args.channel,
                executable_path=args.executable_path,
                settle_ms=settle_ms,
                reset_settle_ms=settle_ms,
            )
    except (ValueError, BrowserUnavailableError, DesktopUnavailableError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    tier1_kwargs = (
        {"planner": desktop_context, "encoder": desktop_encoder, "fallback": desktop_fallback}
        if is_desktop
        else {}
    )
    record_target = window if is_desktop else getattr(args, "url", None)

    try:
        try:
            obs = env.reset()
        except BrowserUnavailableError as exc:
            print(f"browser unavailable: {exc}", file=sys.stderr)
            return 2
        vlm_hint = (
            _vlm_control_hint(model, obs, desktop=is_desktop)
            if args.vlm_probe and model is not None
            else None
        )
        report = onboard(
            env,
            obs,
            vlm_hint=vlm_hint,
            tempo_checks=args.tempo_checks,
            check_ms=args.tempo_check_ms,
        )
        _print_onboarding(report)
        obs = env.observe()

        if report.tempo.tempo == "turn_based":
            print("route: turn-based -> Tier 1")
            return _run_tier1(env, obs, args, model, **tier1_kwargs)

        registry = load_registry(args.registry)
        if isinstance(obs.dom_state, Mapping):
            title = str(obs.dom_state.get("title") or "")
        else:
            title = str(getattr(env, "title", "") or window or "")
        skill = match_skill(getattr(env, "url", "") or "", title, registry)
        if skill is None:
            hint = (
                "register a trained .pt with `python -m agent.uga skills register`"
                if is_desktop
                else f"run `python -m agent.uga record --url {record_target}` to collect demos"
            )
            print(f"route: real-time -> no Tier 2 skill matched; {hint}")
        elif not skill.checkpoint_path.is_file():
            hint = (
                "register a trained .pt for this window"
                if is_desktop
                else f"run `python -m agent.uga record --url {record_target}`"
            )
            print(
                f"route: real-time -> skill {skill.name!r} matched but checkpoint is missing: "
                f"{skill.checkpoint_path}; {hint}"
            )
        else:
            print(f"route: real-time -> Tier 2 skill {skill.name!r} ({skill.checkpoint_path})")
            return _run_tier2(env, obs, skill, args)
        print("route: real-time without a Tier 2 skill -> Tier 1 heuristic fallback")
        return _run_tier1(env, obs, args, model, label="Tier 1 fallback", **tier1_kwargs)
    except ForegroundLostError as exc:
        print(f"foreground lost: {exc}", file=sys.stderr)
        return 2
    except DesktopStateError as exc:
        print(f"desktop error: {exc}", file=sys.stderr)
        return 2
    finally:
        env.close()


def cmd_record(args) -> int:
    try:
        url = normalize_url(args.url)
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    from environment.human_recorder import DEFAULT_DEMOS_DIR, HumanRecorder

    try:
        env = BrowserGameEnv(
            url,
            viewport=args.viewport,
            selector=None,
            capture_pixels=True,
            capture_dom=True,
            dom_extractor=DEFAULT_DOM_EXTRACTOR,
            headless=not args.headed,
            channel=args.channel,
            executable_path=args.executable_path,
            settle_ms=args.settle_ms,
            reset_settle_ms=args.settle_ms,
        )
    except (ValueError, BrowserUnavailableError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    registry = load_registry(args.registry)
    skill = match_skill(url, registry=registry)
    if skill is not None and skill.action_map:
        action_map = skill.action_map
        action_names = skill.action_names
    else:
        action_names = (
            "ArrowLeft",
            "ArrowRight",
            "ArrowUp",
            "ArrowDown",
            "Space",
            "Enter",
        )
        action_map = tuple((name,) for name in action_names)

    def mapper(keys: tuple[str, ...]) -> int:
        for index, entry in enumerate(action_map):
            if entry and any(key in entry for key in keys):
                return index
        return 0

    recorder = HumanRecorder(
        env,
        out_dir=args.out or DEFAULT_DEMOS_DIR,
        tick_ms=args.tick_ms,
        action_mapper=mapper,
        action_names=action_names,
    )
    try:
        try:
            recorder.start()
        except BrowserUnavailableError as exc:
            print(f"browser unavailable: {exc}", file=sys.stderr)
            return 2
        print(
            f"recording {args.seconds:.1f}s / {args.steps} ticks - play in the browser "
            f"(skill={skill.name if skill else 'generic'})"
        )
        count = recorder.run(steps=args.steps, duration_s=args.seconds)
        saved = recorder.stop()
        print(f"saved {saved} ({count} steps)")
        return 0
    finally:
        env.close()


def _print_skill(entry: SkillEntry) -> None:
    status = "EXISTS" if entry.checkpoint_path.is_file() else "MISSING"
    patterns = ", ".join(entry.patterns) or "-"
    titles = ", ".join(entry.titles) or "-"
    prefixes = ", ".join(entry.url_prefixes) or "-"
    print(
        f"{entry.name:16s} [{entry.source:7s}] {status:7s} {entry.checkpoint_path}\n"
        f"{'':16s} patterns=[{patterns}] titles=[{titles}] url=[{prefixes}] "
        f"actions={len(entry.action_map) or 'checkpoint'}"
    )


def _split_action(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(",") if part.strip())


def cmd_skills(args) -> int:
    registry_path = args.registry or DEFAULT_REGISTRY_PATH
    try:
        if args.skills_command == "list":
            registry = load_registry(registry_path)
            print(f"registry: {registry.path}")
            for entry in registry.entries:
                _print_skill(entry)
            return 0
        if args.skills_command == "match":
            registry = load_registry(registry_path)
            try:
                url = normalize_url(args.url)
            except (ValueError, FileNotFoundError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            skill = match_skill(url, registry=registry)
            if skill is None:
                print(f"no skill matches {url}")
                return 1
            _print_skill(skill)
            return 0
        if args.skills_command == "register":
            action_map = tuple(_split_action(value) for value in args.action_keys or ())
            entry = SkillEntry(
                name=args.name,
                checkpoint=args.checkpoint,
                patterns=tuple(args.pattern or ()),
                titles=tuple(args.title or ()),
                url_prefixes=tuple(args.url_prefix or ()),
                keys=tuple(args.keys or ()),
                action_map=action_map,
                action_names=tuple(args.action_name or ()),
            )
            path = register_skill(entry, registry_path)
            print(f"registered {entry.name!r} in {path}")
            return 0
        if args.skills_command == "remove":
            removed = remove_skill(args.name, registry_path)
            print(
                f"removed {args.name!r} from {registry_path}"
                if removed
                else f"{args.name!r} was not registered in {registry_path}"
            )
            return 0 if removed else 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    raise SystemExit(f"unknown skills command {args.skills_command!r}")


def _add_browser_options(parser: argparse.ArgumentParser, *, headed_default: bool = False) -> None:
    parser.add_argument(
        "--headed",
        action=argparse.BooleanOptionalAction,
        default=headed_default,
        help="show the browser window",
    )
    parser.add_argument("--channel", default=None, help="browser channel, e.g. msedge or chrome")
    parser.add_argument("--executable-path", default=None, help="explicit browser executable")
    parser.add_argument(
        "--viewport",
        type=_viewport,
        default=(800, 600),
        metavar="WxH",
        help="browser viewport as WxH or W,H (default 800,600)",
    )
    parser.add_argument(
        "--settle-ms", type=_non_negative_int, default=0, help="wait after reset/step (ms)"
    )
    parser.add_argument(
        "--registry",
        default=None,
        help=f"skill registry JSON (default: {DEFAULT_REGISTRY_PATH})",
    )


def _add_model_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--api-base", default=None, help="OpenAI-compatible base URL")
    parser.add_argument("--model", default=None, help="chat model name")
    parser.add_argument("--api-key", default=None, help="API key (or use an env var)")
    parser.add_argument(
        "--timeout", type=_positive_float, default=DEFAULT_TIMEOUT_S, help="model timeout (s)"
    )
    parser.add_argument(
        "--image",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="attach the screenshot to model requests (default: on)",
    )
    parser.add_argument(
        "--vlm-probe",
        action="store_true",
        help="ask the configured VLM to classify the control family",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m agent.uga",
        description="Universal browser player: onboard a game, then route Tier 1 or Tier 2.",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    play = sub.add_parser("play", help="onboard a URL/file or desktop window and play it")
    play_target = play.add_mutually_exclusive_group(required=True)
    play_target.add_argument("--url", help="game URL or local HTML file")
    play_target.add_argument(
        "--window", help="desktop window title to play (native Windows window)"
    )
    play.add_argument(
        "--refocus",
        action="store_true",
        help="refocus the desktop window once at the start of the run (only with --window)",
    )
    play.add_argument("--steps", type=_positive_int, default=20, help="maximum decisions")
    play.add_argument("--seed", type=int, default=0)
    play.add_argument("--max-retries", type=_non_negative_int, default=2)
    play.add_argument(
        "--tempo-checks", type=_positive_int, default=2, help="NOOP tempo checks (default 2)"
    )
    play.add_argument(
        "--tempo-check-ms", type=_positive_int, default=750, help="ms per tempo check"
    )
    _add_browser_options(play)
    _add_model_options(play)
    play.set_defaults(func=cmd_play)

    record = sub.add_parser("record", help="record human demos through HumanRecorder")
    record.add_argument("--url", required=True, help="game URL or local HTML file")
    record.add_argument("--out", default=None, help="episode output directory")
    record.add_argument("--tick-ms", type=_positive_int, default=50)
    record.add_argument("--steps", type=_positive_int, default=400)
    record.add_argument("--seconds", type=float, default=20.0)
    _add_browser_options(record, headed_default=True)
    record.set_defaults(func=cmd_record)

    skills = sub.add_parser("skills", help="list/match/register/remove Tier 2 skills")
    skills_sub = skills.add_subparsers(dest="skills_command", required=True, metavar="<subcommand>")
    for name, help_text in (
        ("list", "show built-in and registered skills"),
        ("match", "resolve one URL to a skill"),
        ("register", "add or replace a skill"),
        ("remove", "delete a locally registered skill"),
    ):
        command = skills_sub.add_parser(name, help=help_text)
        command.add_argument(
            "--registry", default=None, help=f"registry JSON (default: {DEFAULT_REGISTRY_PATH})"
        )
        if name == "match":
            command.add_argument("--url", required=True)
        if name == "register":
            command.add_argument("--name", required=True)
            command.add_argument("--checkpoint", required=True, help="path to the .pt file")
            command.add_argument("--pattern", action="append", default=None)
            command.add_argument("--title", action="append", default=None)
            command.add_argument("--url-prefix", action="append", default=None)
            command.add_argument("--keys", action="append", default=None)
            command.add_argument(
                "--action-keys",
                action="append",
                default=None,
                help="one action's comma-separated keys, repeat per action ('' = NOOP)",
            )
            command.add_argument("--action-name", action="append", default=None)
        if name == "remove":
            command.add_argument("--name", required=True)
    skills.set_defaults(func=cmd_skills)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
