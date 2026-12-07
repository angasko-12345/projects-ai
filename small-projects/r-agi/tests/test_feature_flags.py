"""Feature switches reach the engines that are already running."""

from __future__ import annotations

import config
from core.brain import Brain


def test_every_flag_applies_without_a_rebuild(brain: Brain) -> None:
    off = {name: False for name in config.FEATURES if name != "router"}

    brain.apply_feature_flags(off)

    assert brain.services.flags["relations"] is False
    assert brain.features["relations"] is False
    assert brain.services.knowledge.specificity_tiebreak is False
    assert brain.services.knowledge.coverage_rescue is False
    assert brain.services.relations.enabled is False
    assert brain.services.reasoning.enabled is False
    assert brain.services.snapshots.enabled is False
    assert brain.services.feedback.enabled is False

    brain.apply_feature_flags({name: True for name in off})

    assert brain.services.knowledge.specificity_tiebreak is True
    assert brain.services.knowledge.coverage_rescue is True
    assert brain.services.relations.enabled is True
    assert brain.services.reasoning.enabled is True
    assert brain.services.snapshots.enabled is True
    assert brain.services.feedback.enabled is True


def test_unknown_flag_names_are_ignored(brain: Brain) -> None:
    brain.apply_feature_flags({"not_a_flag": False})

    assert "not_a_flag" not in brain.services.flags
    assert "not_a_flag" not in brain.features
