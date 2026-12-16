"""Environment package: pixel-only toy environments for pipeline experiments.

The learning path exposes rendered frames only; ball/paddle coordinates,
velocities, scores, and collision flags are never in observations or info.
"""

__all__ = [
    "ToyPongEnv",
    "NOOP",
    "LEFT",
    "RIGHT",
    "FrameStack",
    "PreprocessingWrapper",
    "preprocess_frame",
    "ExternalGameEnv",
    "SessionUnavailableError",
    "GameLifecycle",
    "WindowLifecycle",
    "Clock",
    "SystemClock",
    "RewardProvider",
    "NullReward",
    "NullRewardProvider",
    "RewardResult",
    "EventReward",
    "TerminalPenalty",
    "SurvivalReward",
    "ProgressReward",
    "CompositeReward",
    "make_reward_from_config",
    "make_detector",
    "TerminationProvider",
    "NaturalTerminationProvider",
    "NeverTerminateProvider",
    "StepLimitTermination",
    "make_external_env_from_config",
    "ExternPongTermination",
    "SyncVectorEnv",
    "BrowserGameEnv",
    "Observation",
    "Click",
    "ClickSequence",
    "KeyAction",
    "MouseDrag",
    "MouseDelta",
    "ScrollAction",
    "Action",
    "GameEnv",
    "DesktopGameEnv",
    "DesktopDriver",
    "DesktopUnavailableError",
    "ForegroundLostError",
    "DesktopStateError",
    "desktop_available",
    "BrowserUnavailableError",
    "BrowserStateError",
    "browser_available",
    "ChessBrowserEnv",
    "ChessState",
    "TetrisBrowserEnv",
    "TetrisState",
    "ACTIONS",
    "ACTION_KEYS",
    "ACTION_NAMES",
    "tetris_key_action",
    "tetris_action_index",
    "BreakoutBrowserEnv",
    "BreakoutState",
    "breakout_key_action",
    "breakout_action_index",
    "HumanRecorder",
    "RecordedStep",
    "Episode",
    "save_episode",
    "load_episodes",
]

_TOY_PONG = {"ToyPongEnv", "NOOP", "LEFT", "RIGHT"}
_VEC = {"SyncVectorEnv"}
_PREPROCESSING = {"FrameStack", "PreprocessingWrapper", "preprocess_frame"}
_EXTERN_PONG = {"ExternPongReward", "ExternPongTermination"}
_BROWSER = {
    "BrowserGameEnv",
    "Observation",
    "Click",
    "ClickSequence",
    "KeyAction",
    "MouseDrag",
    "MouseDelta",
    "ScrollAction",
    "Action",
    "BrowserUnavailableError",
    "BrowserStateError",
    "browser_available",
}
_GAME_ENV = {"GameEnv"}
_DESKTOP = {
    "DesktopGameEnv",
    "DesktopDriver",
    "DesktopUnavailableError",
    "ForegroundLostError",
    "DesktopStateError",
    "desktop_available",
}
_BROWSER_CHESS = {"ChessBrowserEnv", "ChessState"}
_BROWSER_TETRIS = {
    "TetrisBrowserEnv",
    "TetrisState",
    "ACTIONS",
    "ACTION_KEYS",
    "ACTION_NAMES",
    "tetris_key_action",
    "tetris_action_index",
}
_BROWSER_BREAKOUT = {
    "BreakoutBrowserEnv",
    "BreakoutState",
    "breakout_key_action",
    "breakout_action_index",
}
_RECORDER = {"HumanRecorder", "RecordedStep", "Episode", "save_episode", "load_episodes"}
_REWARD = {
    "RewardProvider",
    "NullReward",
    "NullRewardProvider",
    "RewardResult",
    "EventReward",
    "TerminalPenalty",
    "SurvivalReward",
    "ProgressReward",
    "CompositeReward",
    "make_reward_from_config",
    "make_detector",
}


def __getattr__(name: str):
    # Lazy re-export: keeps `python -m environment.toy_pong` warning-free
    # (no submodule import at package init) while allowing
    # `from environment import ToyPongEnv`.
    if name in _TOY_PONG:
        from . import toy_pong

        return getattr(toy_pong, name)
    if name in _VEC:
        from . import vec

        return getattr(vec, name)
    if name in _PREPROCESSING:
        from . import preprocessing

        return getattr(preprocessing, name)
    if name in _EXTERN_PONG:
        from . import extern_pong_rewards

        return getattr(extern_pong_rewards, name)
    if name in _REWARD:
        from . import reward

        return getattr(reward, name)
    if name in _GAME_ENV:
        from . import game_env

        return getattr(game_env, name)
    if name in _DESKTOP:
        from . import desktop_env

        return getattr(desktop_env, name)
    if name in _BROWSER:
        from . import browser_env

        return getattr(browser_env, name)
    if name in _BROWSER_CHESS:
        from . import browser_chess

        return getattr(browser_chess, name)
    if name in _BROWSER_TETRIS:
        from . import browser_tetris

        return getattr(browser_tetris, name)
    if name in _BROWSER_BREAKOUT:
        from . import browser_breakout

        return getattr(browser_breakout, name)
    if name in _RECORDER:
        from . import human_recorder

        return getattr(human_recorder, name)
    if name in __all__:
        from . import external_game

        return getattr(external_game, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
