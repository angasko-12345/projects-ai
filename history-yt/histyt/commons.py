"""Public-domain image fetch from Wikimedia Commons, license-gated.

The fetch only accepts licenses the project already allows. It does not judge
historical authenticity: a period-wrong image can still pass this gate, so the
render review stays with a human.

This module is a thin CLI-friendly wrapper. The provider interface and
per-scene resolution live in ``archive_providers.py``.
"""

import json
import os

from . import archive_providers as ap
from .state import PipelineError
from .visuals import write_assets


def search_images(query, limit=6, timeout=30):
    """Convenience: search Commons only, return candidates."""
    provider = ap.CommonsProvider()
    return provider.search(query, limit=limit, timeout=timeout)


def download_image(url, dest_prefix, timeout=60, retries=2):
    """Convenience: download a single URL to a file."""
    return ap._download_url(url, dest_prefix, timeout=timeout, retries=retries)


def normalize_license(raw):
    """Map a Commons license string to a canonical name, else None."""
    return ap.normalize_license(raw)


def rank_candidates(candidates, subject="", min_width=ap.MIN_WIDTH, min_height=ap.MIN_HEIGHT):
    """Drop unusable images, then order the rest deterministically."""
    return ap.rank_candidates(
        candidates, subject=subject, min_width=min_width, min_height=min_height
    )


def fetch_images(runs_dir, video_id, query, limit=4, timeout=60):
    """Search Commons, license-filter, download, and merge into assets.json."""
    provider = ap.CommonsProvider()
    candidates = provider.search(query, limit=limit, timeout=timeout)
    if not candidates:
        raise PipelineError(
            f"no allowed-license images for {query!r}; try a broader query or add assets manually"
        )
    vdir = os.path.join(runs_dir, video_id)
    img_dir = os.path.join(vdir, "images")
    assets_path = os.path.join(vdir, "assets.json")
    assets = []
    if os.path.isfile(assets_path):
        with open(assets_path, encoding="utf-8") as f:
            assets = json.load(f)
    added = []
    for index, candidate in enumerate(candidates, 1):
        prefix = os.path.join(img_dir, f"commons_{index:02d}")
        path = provider.download(candidate, prefix, timeout=timeout)
        asset = {
            "path": path,
            "license": candidate["license"],
            "source_url": candidate["page_url"],
            "attribution": candidate["attribution"] or candidate["title"],
            "tier": "primary"
            if candidate["license"] in ("public domain", "us federal work")
            else "secondary",
        }
        assets.append(asset)
        added.append(asset)
    write_assets(runs_dir, video_id, assets)
    return added


def fetch_scene_images(runs_dir, video_id, cfg=None, limit=10, timeout=60):
    """Delegate to ``archive_providers.fetch_scene_images``."""
    return ap.fetch_scene_images(runs_dir, video_id, cfg, limit=limit, timeout=timeout)
