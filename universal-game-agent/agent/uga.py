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
import math
import os
import random
import re
import sys
import time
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
from interface.abort import AbortController, UserAbortError
from interface.guard import (
    AntiCheatRefusal,
    AttachRefusedError,
    AttachVerdict,
    LiveMultiplayerRefusal,
    guard_attach,
)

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
from . import uga_config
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


def _temperature(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= 2.0:
        raise argparse.ArgumentTypeError(f"must be in [0, 2], got {value!r}")
    return number


def _resolve_temperature(args) -> float:
    """Explicit ``--temperature`` wins; else 0.0 for a seeded run, 0.4 live."""
    value = getattr(args, "temperature", None)
    if value is not None:
        return float(value)
    return 0.0 if getattr(args, "seed", None) is not None else 0.4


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


DEFAULT_VLM_API_BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"


def _strip_wrapping_quotes(value: str) -> str:
    """Drop one pair of matching quotes around a pasted path or URL.

    Windows "Copy as path" yields ``"C:\\dir\\game.html"``; the quotes would
    otherwise survive into ``Path(...)`` and make an existing file look
    missing.
    """
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1].strip()
    return text


def _api_key_source(api_base: str | None) -> str | None:
    """Name of the environment variable holding an API key, or None.

    Mirrors ``chess_planner.resolve_api_key``; only the variable name is
    returned, never the value, so callers can confirm detection without
    printing the key.
    """
    for name in ("UGA_LLM_API_KEY", "UGA_API_KEY", "OPENAI_API_KEY"):
        if os.environ.get(name):
            return name
    host = (urlsplit(api_base or "").hostname or "").lower()
    if host == "generativelanguage.googleapis.com":
        for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            if os.environ.get(name):
                return name
    return None


def _make_abort() -> AbortController:
    return AbortController()


def _check_abort(abort) -> None:
    if abort is None:
        return
    poll = getattr(abort, "poll", None)
    if callable(poll):
        if poll():
            raise UserAbortError("aborted by Ctrl+F12")
        return
    check = getattr(abort, "check", None)
    if callable(check):
        check()
        return
    if callable(abort) and abort():
        raise UserAbortError("aborted by Ctrl+F12")


def _stdin_is_tty() -> bool:
    try:
        return bool(sys.stdin.isatty())
    except Exception:
        return False


def _make_desktop_env(window, args):
    settle_ms = getattr(args, "settle_ms", 0)
    return DesktopGameEnv(
        window,
        settle_ms=settle_ms,
        reset_settle_ms=settle_ms,
        refocus=getattr(args, "refocus", False),
    )


def _make_browser_env(url, args):
    settle_ms = getattr(args, "settle_ms", 0)
    return BrowserGameEnv(
        url,
        viewport=getattr(args, "viewport", (1280, 900)),
        selector=None,
        capture_pixels=True,
        capture_dom=True,
        dom_extractor=DEFAULT_DOM_EXTRACTOR,
        headless=not getattr(args, "headed", False),
        channel=getattr(args, "channel", None),
        executable_path=getattr(args, "executable_path", None),
        settle_ms=settle_ms,
        reset_settle_ms=settle_ms,
    )


def _guard_target(title, hwnd=None, allow_live=False, stream=None) -> AttachVerdict:
    return guard_attach(title, hwnd=hwnd, allow_live=allow_live, stream=stream)


def _list_windows() -> list[tuple[int, str]]:
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        try:
            console_hwnd = int(user32.GetConsoleWindow())
        except Exception:
            console_hwnd = 0
        results: list[tuple[int, str]] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _callback(hwnd, _lparam):
            try:
                hwnd_value = int(hwnd)
            except Exception:
                return True
            if hwnd_value == console_hwnd:
                return True
            try:
                length = int(user32.GetWindowTextLengthW(hwnd))
                if length <= 0:
                    return True
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                title = buffer.value.strip()
            except Exception:
                return True
            if title:
                results.append((hwnd_value, title))
            return True

        user32.EnumWindows(callback_type(_callback), 0)
        return results
    except Exception:
        return []


def _resolve_ocr(args):
    """Return the OCR callable for Step 0 only, or None.

    OCR is expensive (seconds per full-size frame), so it is imported
    lazily and only when ``--ocr`` was given. It is never passed into the
    real-time loop: callers route this return value to ``onboard`` only.
    """
    if not getattr(args, "ocr", False):
        return None
    try:
        from environment import ocr as ocr_module
    except Exception:
        print("ocr: rapidocr-onnxruntime not installed; ignoring --ocr", file=sys.stderr)
        return None
    try:
        available = bool(ocr_module.available())
    except Exception:
        available = False
    if not available:
        print("ocr: rapidocr-onnxruntime not installed; ignoring --ocr", file=sys.stderr)
        return None
    print("ocr: on (local rapidocr, ~2-6 s per full-size frame, step 0 only)")
    return ocr_module.extract


def _model_is_configured(args, cfg=None) -> bool:
    api_base = getattr(args, "api_base", None) or (cfg.api_base if cfg is not None else None)
    model_name = getattr(args, "model", None) or (cfg.model_name if cfg is not None else None)
    return bool(resolve_api_base(api_base) and resolve_model_name(model_name))


def _apply_config_model(args, cfg) -> None:
    if cfg is None:
        return
    if not getattr(args, "api_base", None) and cfg.api_base:
        try:
            args.api_base = cfg.api_base
        except Exception:
            pass
    if not getattr(args, "model", None) and cfg.model_name:
        try:
            args.model = cfg.model_name
        except Exception:
            pass
    if getattr(args, "timeout", None) is None and cfg.timeout_s is not None:
        try:
            args.timeout = cfg.timeout_s
        except Exception:
            pass


def _make_escalation(model, args, is_desktop):
    memory = TurnMemory()
    planner = desktop_context if is_desktop else web_context
    encoder = desktop_encoder if is_desktop else web_encoder
    fallback = desktop_fallback if is_desktop else web_fallback
    rng = random.Random(getattr(args, "seed", None))
    max_retries = getattr(args, "max_retries", 2)

    def escalation(obs):
        try:
            context = planner(obs, memory=memory)
        except TypeError:
            context = planner(obs)
        token = None
        if model is not None:
            for attempt in range(int(max_retries) + 1):
                try:
                    propose_context = getattr(model, "propose_context", None)
                    if callable(propose_context):
                        proposal = propose_context(context, attempt)
                    else:
                        proposal = model.propose(context.prompt, context.candidates, attempt)
                except MoveModelError:
                    continue
                if proposal is not None and str(proposal).strip() in context.candidates:
                    token = str(proposal).strip()
                    break
        if token is None:
            token = fallback(context, rng)
        return encoder(obs, token)

    return escalation


def _make_explorer(args, abort=None, ocr=None):
    from .adaptive_explorer import AdaptiveExplorerAgent

    cfg = getattr(args, "_uga_config", None)
    mode = getattr(args, "_resolved_mode", None) or getattr(args, "mode", None)
    if cfg is not None and not mode:
        mode = cfg.mode
    if not mode:
        mode = "zero"
    kwargs = {
        "seed": getattr(args, "seed", None),
        "ocr": ocr,
        "abort": abort,
        "clock": time.monotonic,
    }
    if mode == "allow-vlm":
        if _model_is_configured(args, cfg):
            _apply_config_model(args, cfg)
            model = _model_from_args(args)
            if model is not None:
                is_desktop = getattr(args, "window", None) is not None
                kwargs["allow_vlm"] = True
                kwargs["escalation"] = _make_escalation(model, args, is_desktop)
            else:
                print(
                    "warning: --mode allow-vlm but no model configured; "
                    "continuing with allow_vlm=False",
                    file=sys.stderr,
                )
                kwargs["allow_vlm"] = False
        else:
            print(
                "warning: --mode allow-vlm but no model configured; "
                "continuing with allow_vlm=False",
                file=sys.stderr,
            )
            kwargs["allow_vlm"] = False
    else:
        kwargs["allow_vlm"] = False
    return AdaptiveExplorerAgent(**kwargs)


def _make_agent(args, obs=None, plan_context=None, *, abort=None, ocr=None):
    return _make_explorer(
        args,
        abort if abort is not None else _make_abort(),
        ocr,
    )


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
            temperature=_resolve_temperature(args),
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
    abort=None,
) -> int:
    memory = TurnMemory()
    seed = getattr(args, "seed", None)
    heuristic = (
        HeuristicMoveModel(rng=random.Random(seed)) if seed is not None else HeuristicMoveModel()
    )
    agent = SlowPlannerAgent(
        planner=lambda observation: planner(observation, memory=memory),
        encoder=encoder,
        model=model if model is not None else heuristic,
        fallback=fallback,
        max_retries=args.max_retries,
        seed=seed,
    )
    memory.reset(obs)
    for step in range(1, args.steps + 1):
        _check_abort(abort)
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


def _run_tier2(
    env: BrowserGameEnv, obs: Observation, skill: SkillEntry, args, *, abort=None
) -> int:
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
        _check_abort(abort)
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


def _run_explorer(env, obs, args, abort=None, ocr=None) -> int:
    agent = _make_explorer(args, abort, ocr)
    reset = getattr(agent, "reset", None)
    if callable(reset):
        try:
            reset()
        except UserAbortError:
            raise
        except Exception:
            pass
    steps = getattr(args, "steps", 20)
    for step in range(1, steps + 1):
        _check_abort(abort)
        action = agent.act(obs)
        obs = env.step(action)
        keys = getattr(action, "keys", None)
        detail = f"keys={keys}" if keys is not None else f"action={type(action).__name__}"
        print(f"{step:03d} [zero] {detail} {_page_excerpt(obs)}".rstrip())
    return 0


_run_zero_llm = _run_explorer


def _resolve_config(args):
    config_arg = getattr(args, "config", None)
    config_file = Path(config_arg).expanduser() if config_arg else None
    cfg = uga_config.load(config_file)
    return cfg, config_file


def cmd_play(args) -> int:
    if getattr(args, "interactive", False):
        return cmd_interactive(args)
    is_desktop = getattr(args, "window", None) is not None
    window = getattr(args, "window", None)
    url = None
    if not is_desktop:
        try:
            url = normalize_url(getattr(args, "url", None))
        except (ValueError, FileNotFoundError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    cfg, _config_file = _resolve_config(args)
    mode = getattr(args, "mode", None) or cfg.mode or "zero"
    if mode not in uga_config.MODES:
        print(f"error: invalid mode {mode!r}", file=sys.stderr)
        return 2
    try:
        args._resolved_mode = mode
        args._uga_config = cfg
    except Exception:
        pass
    abort = _make_abort()
    allow_live = bool(getattr(args, "allow_live", False))
    if is_desktop:
        try:
            _guard_target(window, getattr(args, "hwnd", None), allow_live, sys.stderr)
        except (AntiCheatRefusal, LiveMultiplayerRefusal, AttachRefusedError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 3
    model = None
    if mode == "vlm":
        _apply_config_model(args, cfg)
        model = _model_from_args(args)
    env = None
    try:
        try:
            if is_desktop:
                env = _make_desktop_env(window, args)
            else:
                env = _make_browser_env(url, args)
        except (ValueError, BrowserUnavailableError, DesktopUnavailableError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

        tier1_kwargs = (
            {
                "planner": desktop_context,
                "encoder": desktop_encoder,
                "fallback": desktop_fallback,
            }
            if is_desktop
            else {}
        )
        record_target = window if is_desktop else getattr(args, "url", None)
        ocr_callable = _resolve_ocr(args)

        try:
            try:
                obs = env.reset()
            except BrowserUnavailableError as exc:
                print(f"browser unavailable: {exc}", file=sys.stderr)
                return 2
            vlm_hint = (
                _vlm_control_hint(model, obs, desktop=is_desktop)
                if mode == "vlm" and getattr(args, "vlm_probe", False) and model is not None
                else None
            )
            report = onboard(
                env,
                obs,
                vlm_hint=vlm_hint,
                tempo_checks=getattr(args, "tempo_checks", 2),
                check_ms=getattr(args, "tempo_check_ms", 750),
                ocr=ocr_callable,
                abort=abort,
            )
            _print_onboarding(report)
            obs = env.observe()

            if mode in ("zero", "allow-vlm"):
                print("route: zero-llm -> AdaptiveExplorerAgent (no model, no network)")
                return _run_explorer(env, obs, args, abort, None)

            if report.tempo.tempo == "turn_based":
                print("route: turn-based -> Tier 1")
                return _run_tier1(env, obs, args, model, abort=abort, **tier1_kwargs)

            registry = load_registry(getattr(args, "registry", None))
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
                return _run_tier2(env, obs, skill, args, abort=abort)
            print("route: real-time without a Tier 2 skill -> Tier 1 heuristic fallback")
            return _run_tier1(
                env, obs, args, model, label="Tier 1 fallback", abort=abort, **tier1_kwargs
            )
        except UserAbortError:
            print("aborted by Ctrl+F12", file=sys.stderr)
            return 130
        except (AntiCheatRefusal, LiveMultiplayerRefusal, AttachRefusedError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 3
        except ForegroundLostError as exc:
            print(f"foreground lost: {exc}", file=sys.stderr)
            return 2
        except DesktopStateError as exc:
            print(f"desktop error: {exc}", file=sys.stderr)
            return 2
    finally:
        if env is not None:
            release_all = getattr(env, "release_all", None)
            if callable(release_all):
                try:
                    release_all()
                except Exception:
                    pass
            close = getattr(env, "close", None)
            if callable(close):
                close()


def _interactive_play_args(source, cfg, selected, config_file) -> argparse.Namespace:
    def _get(name, default):
        value = getattr(source, name, None) if source is not None else None
        return default if value is None else value

    is_window = selected.get("kind") == "window"
    return argparse.Namespace(
        window=selected.get("value") if is_window else None,
        url=None if is_window else selected.get("value"),
        hwnd=selected.get("hwnd") if is_window else None,
        refocus=_get("refocus", False),
        steps=_get("steps", 20),
        seed=_get("seed", None),
        temperature=_get("temperature", None),
        max_retries=_get("max_retries", 2),
        tempo_checks=_get("tempo_checks", 2),
        tempo_check_ms=_get("tempo_check_ms", 750),
        headed=_get("headed", False),
        channel=_get("channel", None),
        executable_path=_get("executable_path", None),
        viewport=_get("viewport", (1280, 900)),
        settle_ms=_get("settle_ms", 0),
        registry=_get("registry", cfg.registry),
        api_base=_get("api_base", None),
        model=_get("model", None),
        api_key=_get("api_key", None),
        timeout=_get("timeout", DEFAULT_TIMEOUT_S),
        image=_get("image", True),
        vlm_probe=_get("vlm_probe", False),
        mode=cfg.mode,
        allow_live=bool(_get("allow_live", False)),
        config=str(config_file) if config_file is not None else None,
        interactive=False,
        ocr=bool(_get("ocr", False)),
    )


def cmd_interactive(args=None) -> int:
    if not _stdin_is_tty():
        build_parser().print_usage(sys.stderr)
        return 2
    config_arg = getattr(args, "config", None) if args is not None else None
    config_file = Path(config_arg).expanduser() if config_arg else None
    cfg = uga_config.load(config_file)
    resolved_path = config_file if config_file is not None else uga_config.config_path()

    selected = None
    if args is not None and getattr(args, "window", None):
        selected = {
            "kind": "window",
            "value": args.window,
            "hwnd": getattr(args, "hwnd", None),
        }
    elif args is not None and getattr(args, "url", None):
        try:
            selected = {"kind": "url", "value": normalize_url(args.url), "hwnd": None}
        except (ValueError, FileNotFoundError):
            selected = None

    def _store(kind, value):
        nonlocal cfg
        cfg = uga_config.add_recent(cfg, kind, value)
        try:
            uga_config.save(cfg, resolved_path)
        except OSError as exc:
            print(f"warning: could not save config ({exc})", file=sys.stderr)

    def _note_bad(message):
        nonlocal bad_inputs
        bad_inputs += 1
        print(message, file=sys.stderr)
        return bad_inputs >= 3

    def _launch_selected() -> int:
        play_args = _interactive_play_args(args, cfg, selected, resolved_path)
        return cmd_play(play_args)

    def _ask_launch_now():
        """True to launch, False to stay in the menu, None when input closed."""
        try:
            answer = input("Launch now? [Y/n] ")
        except EOFError:
            print("error: input closed", file=sys.stderr)
            return None
        return answer.strip().lower() not in ("n", "no")

    def _prompt_vlm_config(current_cfg):
        """Ask once for a missing API base or model and return the updated config."""
        api_base = current_cfg.api_base
        if not api_base:
            raw = input(f"API base [{DEFAULT_VLM_API_BASE}]: ")
            api_base = raw.strip() or DEFAULT_VLM_API_BASE
        model_name = current_cfg.model_name
        if not model_name:
            raw = input("Model (e.g. gemma-4-31b-it): ")
            model_name = raw.strip() or None
        updated = uga_config.set_model(current_cfg, api_base=api_base, model_name=model_name)
        source = _api_key_source(api_base)
        if source:
            print(f"api key: {source} detected (value hidden)")
        else:
            print("api key: none detected; set GEMINI_API_KEY or OPENAI_API_KEY before playing vlm")
        if not updated.model_name:
            print("model: not set; press [4] again to configure it")
        return updated

    bad_inputs = 0
    while True:
        print("uga - universal game agent")
        if selected is None:
            target = "(none)"
        else:
            target = f"{selected.get('kind')}: {selected.get('value')}"
        print(f"Target: {target}  |  Mode: {cfg.mode}")
        print()
        print("  [1] Pick open window")
        print("  [2] Browser URL or local file")
        print("  [3] Recent targets")
        print(f"  [4] Mode: zero (default) / allow-vlm / vlm      current: {cfg.mode}")
        print()
        print("Press Enter to play, q to quit.")
        try:
            choice = input("Choice: ")
        except EOFError:
            print("error: input closed", file=sys.stderr)
            return 2
        text = choice.strip()
        lowered = text.lower()
        if lowered == "q":
            return 0
        if text == "":
            if selected is None:
                if _note_bad("error: choose a target first"):
                    print("error: too many invalid inputs", file=sys.stderr)
                    return 2
                continue
            return _launch_selected()
        if text == "1":
            windows = _list_windows()
            if not windows:
                print("no open windows found", file=sys.stderr)
                continue
            for index, (_hwnd, title) in enumerate(windows, start=1):
                print(f"  [{index}] {title}")
            try:
                raw = input("Window number: ")
            except EOFError:
                print("error: input closed", file=sys.stderr)
                return 2
            try:
                number = int(raw.strip())
            except ValueError:
                number = 0
            if not 1 <= number <= len(windows):
                if _note_bad("error: invalid window number"):
                    print("error: too many invalid inputs", file=sys.stderr)
                    return 2
                continue
            hwnd, title = windows[number - 1]
            selected = {"kind": "window", "value": title, "hwnd": hwnd}
            _store("window", title)
            bad_inputs = 0
            launch = _ask_launch_now()
            if launch is None:
                return 2
            if launch:
                return _launch_selected()
            continue
        if text == "2":
            try:
                raw_url = input("URL or file: ")
            except EOFError:
                print("error: input closed", file=sys.stderr)
                return 2
            value = _strip_wrapping_quotes(raw_url)
            if not value:
                if _note_bad("error: URL or file is required"):
                    print("error: too many invalid inputs", file=sys.stderr)
                    return 2
                continue
            try:
                normalized = normalize_url(value)
            except (ValueError, FileNotFoundError) as exc:
                if _note_bad(f"error: {exc}"):
                    print("error: too many invalid inputs", file=sys.stderr)
                    return 2
                continue
            selected = {"kind": "url", "value": normalized, "hwnd": None}
            _store("url", normalized)
            bad_inputs = 0
            launch = _ask_launch_now()
            if launch is None:
                return 2
            if launch:
                return _launch_selected()
            continue
        if text == "3":
            if not cfg.recent:
                print("no recent targets", file=sys.stderr)
                continue
            for index, entry in enumerate(cfg.recent, start=1):
                print(f"  [{index}] {entry.get('kind')}: {entry.get('value')}")
            try:
                raw = input("Recent number: ")
            except EOFError:
                print("error: input closed", file=sys.stderr)
                return 2
            try:
                number = int(raw.strip())
            except ValueError:
                number = 0
            if not 1 <= number <= len(cfg.recent):
                if _note_bad("error: invalid recent number"):
                    print("error: too many invalid inputs", file=sys.stderr)
                    return 2
                continue
            entry = cfg.recent[number - 1]
            kind = entry.get("kind")
            value = entry.get("value")
            hwnd = None
            if kind == "window":
                for candidate_hwnd, candidate_title in _list_windows():
                    if candidate_title == value:
                        hwnd = candidate_hwnd
                        break
            selected = {"kind": kind, "value": value, "hwnd": hwnd}
            if kind in ("window", "url") and isinstance(value, str) and value:
                _store(kind, value)
            bad_inputs = 0
            launch = _ask_launch_now()
            if launch is None:
                return 2
            if launch:
                return _launch_selected()
            continue
        if text == "4":
            modes = uga_config.MODES
            current = modes.index(cfg.mode) if cfg.mode in modes else 0
            cfg = uga_config.remember_mode(cfg, modes[(current + 1) % len(modes)])
            if cfg.mode in ("vlm", "allow-vlm"):
                try:
                    cfg = _prompt_vlm_config(cfg)
                except EOFError:
                    print("error: input closed", file=sys.stderr)
                    return 2
            try:
                uga_config.save(cfg, resolved_path)
            except OSError as exc:
                print(f"warning: could not save config ({exc})", file=sys.stderr)
            print(f"mode: {cfg.mode}")
            bad_inputs = 0
            continue
        if _note_bad("error: invalid choice"):
            print("error: too many invalid inputs", file=sys.stderr)
            return 2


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
        default=(1280, 900),
        metavar="WxH",
        help="browser viewport as WxH or W,H (default 1280,900)",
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
    play_target = play.add_mutually_exclusive_group(required=False)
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
    play.add_argument(
        "--seed",
        type=int,
        default=None,
        help="RNG seed for reproducible runs (default: OS entropy)",
    )
    play.add_argument(
        "--temperature",
        type=_temperature,
        default=None,
        help="model sampling temperature (default: 0.4, or 0.0 when --seed is set)",
    )
    play.add_argument("--max-retries", type=_non_negative_int, default=2)
    play.add_argument(
        "--tempo-checks", type=_positive_int, default=2, help="NOOP tempo checks (default 2)"
    )
    play.add_argument(
        "--tempo-check-ms", type=_positive_int, default=750, help="ms per tempo check"
    )
    _add_browser_options(play)
    _add_model_options(play)
    play.add_argument(
        "--mode",
        choices=uga_config.MODES,
        default=None,
        help="zero-llm (default), allow-vlm escalation, or vlm planning",
    )
    play.add_argument(
        "--allow-live",
        action="store_true",
        help="acknowledge the live-multiplayer attach risk without prompting",
    )
    play.add_argument(
        "--config",
        default=None,
        help="config JSON path (default: $UGA_CONFIG or ~/.uga/config.json)",
    )
    play.add_argument(
        "--interactive",
        action="store_true",
        help="launch the interactive target/mode menu",
    )
    play.add_argument(
        "--ocr",
        action="store_true",
        help="use local OCR for Step 0 only (slow; off by default)",
    )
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
    effective = list(sys.argv[1:]) if argv is None else list(argv)
    if effective == [] or effective == ["--interactive"]:
        return cmd_interactive(
            argparse.Namespace(
                config=None,
                mode=None,
                allow_live=False,
                interactive=True,
                ocr=False,
            )
        )
    args = build_parser().parse_args(effective)
    if getattr(args, "command", None) == "play" and not getattr(args, "interactive", False):
        if getattr(args, "url", None) is None and getattr(args, "window", None) is None:
            build_parser().error("play requires --url or --window")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
