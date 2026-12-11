import json
import os

import pytest

from histyt import scenes, visual_spec, visuals
from histyt.script_stage import generate_script
from histyt.state import GateError
from histyt.visuals import visuals_stage
from histyt.voice_stage import voice_stage


def _prepared(runs, cfg, make_video):
    vid = make_video()
    generate_script(runs, vid, cfg)
    from histyt import pipeline
    pipeline.approve_script(runs, vid)
    voice_stage(runs, vid, cfg)
    return vid


def test_scenes_require_script_approval(runs, cfg, make_video):
    vid = make_video()
    generate_script(runs, vid, cfg)
    with pytest.raises(GateError):
        scenes.build_manifest(runs, vid, cfg)


def test_manifest_has_one_scene_per_claim_and_real_timings(runs, cfg, make_video):
    vid = _prepared(runs, cfg, make_video)
    manifest = scenes.build_manifest(runs, vid, cfg)
    vdir = os.path.join(runs, vid)
    with open(os.path.join(vdir, "script_meta.json"), encoding="utf-8") as f:
        meta = json.load(f)
    with open(os.path.join(vdir, "durations.json"), encoding="utf-8") as f:
        durations = json.load(f)
    assert len(manifest["scenes"]) == len(meta["claims"])
    assert abs(manifest["total_duration"]
               - sum(float(d["duration"]) for d in durations)) < 0.01
    assert all(entry.get("scene_id") for entry in durations)
    assert manifest["style_lock"]
    assert manifest["scenes"][0]["continuity_ref"].startswith("style:")
    sections = {scene["section"] for scene in manifest["scenes"]}
    if len(sections) > 1:
        assert any(scene["transition"] == "dissolve" for scene in manifest["scenes"])
    assert manifest["scenes"][0]["transition"] == "cut"


def test_manifest_scenes_carry_the_visual_spec(runs, cfg, make_video):
    vid = _prepared(runs, cfg, make_video)
    manifest = scenes.build_manifest(runs, vid, cfg)
    for scene in manifest["scenes"]:
        assert scene["visual_type"] in visual_spec.VISUAL_TYPES
        assert scene["visual_queries"]
        assert scene["visual_query"] == scene["visual_queries"][0]
        assert scene["subject"]
        assert scene["period_note"]
        assert scene["authenticity_risk"] in ("low", "medium", "high")
        assert scene["asset_status"] == "pending"


def test_visuals_stage_keeps_pinned_scene_assets(runs, cfg, make_video):
    vid = _prepared(runs, cfg, make_video)
    manifest = scenes.build_manifest(runs, vid, cfg)
    vdir = os.path.join(runs, vid)
    rows = []
    for scene in manifest["scenes"]:
        path = os.path.join(vdir, "images", f"{scene['scene_id']}_commons.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"stub")
        scene["asset"] = path
        scene["asset_status"] = "selected"
        rows.append({"path": path, "license": "public domain",
                     "source_url": "https://commons.example/x", "attribution": "Painter",
                     "scene_id": scene["scene_id"]})
    scenes.save_manifest(runs, vid, manifest)
    visuals.write_assets(runs, vid, rows)
    assets = visuals_stage(runs, vid, cfg)
    assert len(assets) == len(rows)
    reloaded = scenes.load_manifest(runs, vid)
    assert [scene["asset"] for scene in reloaded["scenes"]] == [r["path"] for r in rows]
    assert not os.path.isdir(os.path.join(vdir, "images", "scenes"))


def test_visuals_stage_keeps_partially_pinned_scene_assets(runs, cfg, make_video):
    """Cycling assets must never reassign a scene that already has a pinned asset."""
    vid = _prepared(runs, cfg, make_video)
    vdir = os.path.join(runs, vid)
    images = os.path.join(vdir, "images")
    os.makedirs(images, exist_ok=True)
    pinned_path = os.path.join(images, "SC001_pinned.png")
    other_path = os.path.join(images, "SC002_commons.png")
    for path in (pinned_path, other_path):
        with open(path, "wb") as f:
            f.write(b"stub")
    scenes.save_manifest(runs, vid, {
        "video_id": vid,
        "style_lock": "engraved documentary",
        "total_duration": 0,
        "scenes": [
            {"scene_id": "SC001", "asset": pinned_path, "asset_status": "selected"},
            {"scene_id": "SC002", "asset": None, "asset_status": "pending"},
        ],
    })
    # The pinned asset is not first in assets.json, so index cycling maps
    # SC001 to other_path.
    visuals.write_assets(runs, vid, [
        {"path": other_path, "license": "public domain",
         "source_url": "https://commons.example/y", "attribution": "Painter",
         "scene_id": "SC002"},
        {"path": pinned_path, "license": "public domain",
         "source_url": "https://commons.example/x", "attribution": "Painter",
         "scene_id": "SC001"},
    ])
    visuals_stage(runs, vid, cfg)
    reloaded = scenes.load_manifest(runs, vid)
    assert reloaded["scenes"][0]["asset"] == pinned_path


def test_visuals_assign_scene_assets_and_record_style_lock(runs, cfg, make_video):
    vid = _prepared(runs, cfg, make_video)
    scenes.build_manifest(runs, vid, cfg)
    visuals_stage(runs, vid, cfg)
    manifest = scenes.load_manifest(runs, vid)
    assert all(scene["asset"] for scene in manifest["scenes"])
    assert all(os.path.isfile(scene["asset"]) for scene in manifest["scenes"])
    with open(os.path.join(runs, vid, "assets.json"), encoding="utf-8") as f:
        assets = json.load(f)
    assert len(assets) == len(manifest["scenes"])
    assert all(asset.get("style_lock") for asset in assets)
    assert len({asset["path"] for asset in assets}) == len(assets)
