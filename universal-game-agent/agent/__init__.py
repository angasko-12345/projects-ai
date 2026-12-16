"""Agent package: neural policy/value networks over pixel observations.

Consumes rendered frames (or preprocessed stacks) only; MUST NOT import
game-specific internal state. Also the home of the tiered agent contract
and the Tier 1 slow planner; browser/game wiring lives in
``agent.chess_planner``.
"""

__all__ = [
    "ActorCritic",
    "Agent",
    "MoveModel",
    "PlanContext",
    "SlowPlannerAgent",
    "OpenAICompatibleMoveModel",
    "MultimodalMoveModel",
    "HeuristicMoveModel",
    "ScriptedMoveModel",
    "FastPolicyAgent",
    "FastPolicyNet",
    "FrameStack",
    "desktop_context",
    "desktop_encoder",
    "desktop_fallback",
]

_MODULES = {
    "ActorCritic": "model",
    "Agent": "base",
    "MoveModel": "slow_planner",
    "PlanContext": "slow_planner",
    "SlowPlannerAgent": "slow_planner",
    "OpenAICompatibleMoveModel": "chess_planner",
    "MultimodalMoveModel": "web_game_agent",
    "HeuristicMoveModel": "web_game_agent",
    "ScriptedMoveModel": "web_game_agent",
    "FastPolicyAgent": "fast_policy",
    "FastPolicyNet": "fast_policy",
    "FrameStack": "fast_policy",
    "desktop_context": "desktop_agent",
    "desktop_encoder": "desktop_agent",
    "desktop_fallback": "desktop_agent",
}


def __getattr__(name: str):
    module = _MODULES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(f".{module}", __name__), name)
