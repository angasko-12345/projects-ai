"""Archive image providers behind a shared interface.

Each provider searches one source of public-domain / open-access images,
returns candidates in a common dict format, and can download a candidate
to a local file.

The ``fetch_scene_images`` function in ``commons.py`` iterates the configured
providers in order, so yield is additive — a scene missed by Commons gets a
second chance from the Met, then AIC, then any future provider.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
from abc import ABC, abstractmethod

import requests
from PIL import Image

from .state import PipelineError
from .visuals import hash_distance, image_signature, write_assets

# ── shared constants ────────────────────────────────────────────────────

USER_AGENT = "histyt/0.1.0 (personal history pipeline)"
MAX_BYTES = 15_000_000

LICENSE_MAP = {
    "public domain": "public domain",
    "pd": "public domain",
    "pd-us": "public domain",
    "cc0": "cc0",
    "cc by 4.0": "cc-by",
    "cc by 3.0": "cc-by",
    "cc by 2.0": "cc-by",
    "us federal work": "us federal work",
}

# Default resolution thresholds (overridable in config's `visuals` section).
MIN_WIDTH = 1600
MIN_HEIGHT = 900
MIN_HASH_DISTANCE = 12
MAX_DOWNLOADS_PER_SCENE = 3
HISTORY_WINDOW = 10


# ── shared helpers ──────────────────────────────────────────────────────


def _clean_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def normalize_license(raw: str) -> str | None:
    """Map a human-readable license string to a canonical name, or None."""
    text = _clean_html(raw).lower().strip(" .")
    return LICENSE_MAP.get(text)


def _extension(url: str, content_type: str) -> str:
    ctype = (content_type or "").split(";")[0].strip().lower()
    known = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
    if ctype in known:
        return known[ctype]
    match = re.search(r"\.(jpg|jpeg|png|webp)(?:\?|$)", url.lower())
    return f".{match.group(1)}" if match else ".jpg"


def _download_url(url: str, dest_prefix: str, *, timeout: int = 60, retries: int = 2) -> str:
    """Download one image with https, content-type and size checks.

    Wikimedia rate-limits burst fetches (HTTP 429), so a short backoff per
    request is enough. Callers treat a final failure as the candidate being
    unusable.
    """
    if not url.startswith("https://"):
        raise PipelineError(f"only https image URLs allowed: {url}")
    last_error: BaseException | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(
                url, headers={"User-Agent": USER_AGENT}, timeout=timeout, stream=True
            )
            resp.raise_for_status()
            break
        except requests.RequestException as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(2 * (attempt + 1))
    else:
        raise PipelineError(f"image download failed for {url}: {last_error}")
    content_type = (resp.headers or {}).get("content-type") or ""
    if not content_type.lower().startswith("image/"):
        raise PipelineError(f"not an image content-type for {url}: {content_type or '(missing)'}")
    data = b""
    for chunk in resp.iter_content(65536):
        data += chunk
        if len(data) > MAX_BYTES:
            raise PipelineError(f"image too large for {url} (limit {MAX_BYTES} bytes)")
    if not data:
        raise PipelineError(f"empty image body for {url}")
    dest = dest_prefix + _extension(url, content_type)
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(data)
    return dest


# ── candidate dict format ───────────────────────────────────────────────
#
# Every provider returns a list of candidate dicts with these keys:
#   title         str        display title of the work
#   url           str        direct https URL to the image file
#   page_url      str        source page (for attribution / human review)
#   license       str        canonical license key
#   license_name  str        human-readable license string
#   attribution   str        creator / artist credit (max 200 chars)
#   width         int        pixel width of the image
#   height        int        pixel height of the image
#   file_sha1     str        provider-side content hash (or empty)
#   provider      str        provider name, e.g. "wikimedia-commons"


# ── abstract base ───────────────────────────────────────────────────────


class ArchiveProvider(ABC):
    """Interface for a single archival image source."""

    name: str = ""

    @abstractmethod
    def search(self, query: str, *, limit: int = 6, timeout: int = 30) -> list[dict]:
        """Return candidates matching *query*."""
        ...

    @abstractmethod
    def download(self, candidate: dict, dest_prefix: str, *, timeout: int = 60) -> str:
        """Download the candidate image and return the local file path."""
        ...


# ── Wikimedia Commons ───────────────────────────────────────────────────

COMMONS_API = "https://commons.wikimedia.org/w/api.php"


class CommonsProvider(ArchiveProvider):
    name = "wikimedia-commons"

    def search(self, query, *, limit=6, timeout=30):
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {query}",
            "gsrnamespace": 6,
            "gsrlimit": max(1, min(int(limit), 20)),
            "prop": "imageinfo",
            "iiprop": "url|extmetadata|size|sha1",
            "iiurlwidth": 1920,
        }
        try:
            resp = requests.get(
                COMMONS_API, params=params, headers={"User-Agent": USER_AGENT}, timeout=timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise PipelineError(f"Commons search failed for {query!r}: {exc}") from exc
        pages = ((data.get("query") or {}).get("pages") or {}).values()
        candidates: list[dict] = []
        for page in sorted(pages, key=lambda p: p.get("index", 99)):
            info = (page.get("imageinfo") or [{}])[0]
            metadata = info.get("extmetadata") or {}
            license_name = (metadata.get("LicenseShortName") or {}).get("value", "")
            license_id = normalize_license(license_name)
            if not license_id:
                continue
            url = info.get("thumburl") or info.get("url") or ""
            if not url.startswith("https://"):
                continue
            candidates.append(
                {
                    "title": page.get("title", ""),
                    "url": url,
                    "page_url": info.get("descriptionurl")
                    or f"https://commons.wikimedia.org/wiki/{page.get('title', '')}",
                    "license": license_id,
                    "license_name": _clean_html(license_name),
                    "attribution": _clean_html((metadata.get("Artist") or {}).get("value", ""))[
                        :200
                    ],
                    "width": int(info.get("width") or 0),
                    "height": int(info.get("height") or 0),
                    "file_sha1": info.get("sha1") or "",
                    "provider": self.name,
                }
            )
        return candidates

    def download(self, candidate, dest_prefix, *, timeout=60):
        return _download_url(candidate["url"], dest_prefix, timeout=timeout, retries=2)


# ── Metropolitan Museum of Art ──────────────────────────────────────────

MET_API = "https://collectionapi.metmuseum.org/public/collection/v1"


class MetProvider(ArchiveProvider):
    """Search the Met's public-domain collection (CC0, no key needed).

    Open Access images are CC0. The API returns only objects that have an
    image; we filter for ``isPublicDomain`` and a non-empty ``primaryImage``
    URL on the detail endpoint.
    """

    name = "met"

    def search(self, query, *, limit=6, timeout=30):
        search_url = f"{MET_API}/search"
        params = {
            "q": query,
            "hasImages": True,
        }
        try:
            resp = requests.get(
                search_url, params=params, headers={"User-Agent": USER_AGENT}, timeout=timeout
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise PipelineError(f"Met search failed for {query!r}: {exc}") from exc

        object_ids = data.get("objectIDs") or []
        # Trim to the requested limit, but also fetch enough to account for
        # objects whose detail pages may not be public domain.
        max_ids = min(len(object_ids), limit * 4)
        candidates: list[dict] = []
        for oid in object_ids[:max_ids]:
            if len(candidates) >= limit:
                break
            try:
                detail = requests.get(
                    f"{MET_API}/objects/{oid}",
                    headers={"User-Agent": USER_AGENT},
                    timeout=timeout,
                ).json()
            except (requests.RequestException, ValueError):
                continue
            if not detail.get("isPublicDomain"):
                continue
            image_url = detail.get("primaryImage") or ""
            if not image_url.startswith("https://"):
                continue
            artist = detail.get("artistDisplayName") or ""
            title = detail.get("title") or ""
            detail.get("objectDate") or ""
            detail.get("medium") or ""
            candidates.append(
                {
                    "title": title,
                    "url": image_url,
                    "page_url": detail.get("objectURL")
                    or f"https://www.metmuseum.org/art/collection/search/{oid}",
                    "license": "cc0",
                    "license_name": "CC0",
                    "attribution": f"{artist}"[:200]
                    if artist
                    else "The Metropolitan Museum of Art",
                    # The Met API exposes physical measurements only, never
                    # pixel size; rank_candidates keeps the candidate and
                    # fetch_scene_images verifies the downloaded file.
                    "width": 0,
                    "height": 0,
                    "file_sha1": "",
                    "provider": self.name,
                }
            )
        return candidates

    def download(self, candidate, dest_prefix, *, timeout=60):
        return _download_url(candidate["url"], dest_prefix, timeout=timeout, retries=1)


# ── Art Institute of Chicago ────────────────────────────────────────────

AIC_API = "https://api.artic.edu/api/v1"
IIIF_BASE = "https://www.artic.edu/iiif/2"
# Match the 1920-wide video frame; the old /843,/ request could never clear
# the default 1600px minimum no matter what the artwork's real size was.
IIIF_REQUEST_WIDTH = 1920
_IIIF_INFO_CACHE: dict[str, tuple[int, int]] = {}


def _iiif_dimensions(image_id: str, timeout: int = 30) -> tuple[int, int]:
    """Pixel size from the IIIF info document; (0, 0) when it is unavailable."""
    cached = _IIIF_INFO_CACHE.get(image_id)
    if cached is not None:
        return cached
    size = (0, 0)
    try:
        resp = requests.get(
            f"{IIIF_BASE}/{image_id}/info.json",
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        resp.raise_for_status()
        info = resp.json() or {}
        size = (int(info.get("width") or 0), int(info.get("height") or 0))
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        size = (0, 0)
    _IIIF_INFO_CACHE[image_id] = size
    return size


class AICProvider(ArchiveProvider):
    """Art Institute of Chicago API (CC0, no key needed).

    Images are served via IIIF. The ``image_id`` field in the artwork record
    gives the base IIIF identifier; the image URL is
    ``{IIIF_BASE}/{image_id}/full/{IIIF_REQUEST_WIDTH},/0/default.jpg`` and the
    real pixel size comes from the matching ``info.json``.
    """

    name = "artic"

    def search(self, query, *, limit=6, timeout=30):
        params = {
            "q": query,
            "limit": max(1, min(int(limit) * 2, 100)),
            "fields": "id,title,artist_display,date_display,image_id,"
            "is_public_domain,medium_display,dimensions",
        }
        try:
            resp = requests.get(
                f"{AIC_API}/artworks/search",
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise PipelineError(f"AIC search failed for {query!r}: {exc}") from exc

        candidates: list[dict] = []
        for record in data.get("data") or []:
            if not record.get("is_public_domain"):
                continue
            image_id = record.get("image_id")
            if not image_id:
                continue
            image_url = f"{IIIF_BASE}/{image_id}/full/{IIIF_REQUEST_WIDTH},/0/default.jpg"
            title = record.get("title") or ""
            artist = record.get("artist_display") or ""
            width, height = _iiif_dimensions(image_id, timeout)
            candidates.append(
                {
                    "title": title,
                    "url": image_url,
                    "page_url": f"https://www.artic.edu/artworks/{record.get('id', '')}",
                    "license": "cc0",
                    "license_name": "CC0",
                    "attribution": f"{artist[:190]}" if artist else "Art Institute of Chicago",
                    "width": width,
                    "height": height,
                    "file_sha1": "",
                    "provider": self.name,
                }
            )
            if len(candidates) >= limit:
                break
        return candidates

    def download(self, candidate, dest_prefix, *, timeout=60):
        return _download_url(candidate["url"], dest_prefix, timeout=timeout, retries=1)


# ── provider registry ───────────────────────────────────────────────────

_PROVIDERS: dict[str, type[ArchiveProvider]] = {
    "wikimedia-commons": CommonsProvider,
    "met": MetProvider,
    "artic": AICProvider,
}


def get_provider(name: str) -> ArchiveProvider:
    cls = _PROVIDERS.get(name)
    if cls is None:
        raise PipelineError(
            f"unknown archive provider {name!r}; known: {', '.join(sorted(_PROVIDERS))}"
        )
    return cls()


def configured_providers(cfg: dict | None) -> list[ArchiveProvider]:
    """Return the list of providers enabled by config (default: Commons only)."""
    visuals_cfg = (cfg or {}).get("visuals") or {}
    names = visuals_cfg.get("archive_providers")
    if names:
        return [get_provider(name.strip()) for name in names if name.strip()]
    return [CommonsProvider()]


# ── scene-deduped fetch (shared by all providers) ───────────────────────


def _load_assets(vdir: str) -> list[dict]:
    path = os.path.join(vdir, "assets.json")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def rank_candidates(
    candidates: list[dict],
    subject: str = "",
    min_width: int = MIN_WIDTH,
    min_height: int = MIN_HEIGHT,
) -> list[dict]:
    """Drop unusable images, then order the rest deterministically.

    Rejects anything under the minimum size and anything portrait, because a
    16:9 crop of a tall image cuts the subject. A candidate whose size is not
    known yet (the Met API never reports pixels) is kept and ranked after the
    sized ones; ``fetch_scene_images`` verifies the downloaded file against the
    same policy before accepting it. Ordering is keyword overlap then file
    identity, so the same search always resolves to the same image.
    """
    terms = [word for word in re.findall(r"[a-z0-9]+", (subject or "").lower()) if len(word) > 2]
    scored: list[tuple[int, int, str, dict]] = []
    for candidate in candidates:
        width = int(candidate.get("width") or 0)
        height = int(candidate.get("height") or 0)
        sized = width > 0 and height > 0
        if sized:
            if width < int(min_width) or height < int(min_height):
                continue
            if width / height < 1.2:
                continue
        haystack = f"{candidate.get('title', '')} {candidate.get('attribution', '')}".lower()
        overlap = sum(1 for term in terms if term in haystack)
        identity = (
            candidate.get("file_sha1") or candidate.get("page_url") or candidate.get("url", "")
        )
        scored.append((0 if sized else 1, -overlap, identity, candidate))
    scored.sort(key=lambda row: (row[0], row[1], row[2]))
    return [row[3] for row in scored]


def _history_signatures(runs_dir: str, video_id: str, window: int = HISTORY_WINDOW) -> list[str]:
    """Signatures from the most recently written runs, so images are not reused."""
    if int(window) <= 0 or not os.path.isdir(runs_dir):
        return []
    entries: list[tuple[float, str]] = []
    for name in os.listdir(runs_dir):
        if name == video_id:
            continue
        path = os.path.join(runs_dir, name, "assets.json")
        if os.path.isfile(path):
            entries.append((os.path.getmtime(path), path))
    entries.sort(reverse=True)
    signatures: list[str] = []
    for _, path in entries[: int(window)]:
        try:
            with open(path, encoding="utf-8") as f:
                for asset in json.load(f):
                    if asset.get("phash"):
                        signatures.append(asset["phash"])
        except (OSError, ValueError):
            continue
    return signatures


def image_dimensions(path: str) -> tuple[int, int]:
    """Actual pixel size of a local image, or (0, 0) when it cannot be read."""
    try:
        with Image.open(path) as img:
            return img.size
    except (OSError, ValueError):
        return (0, 0)


def _asset_for_scene(scene: dict, candidate: dict, query: str, path: str, signature: str) -> dict:
    attribution = candidate.get("attribution") or candidate.get("title", "")
    license_name = candidate.get("license_name") or candidate.get("license", "")
    with open(path, "rb") as f:
        file_hash = hashlib.sha256(f.read()).hexdigest()
    width, height = image_dimensions(path)
    return {
        "path": path,
        "license": candidate["license"],
        "license_name": license_name,
        "source_url": candidate.get("page_url", ""),
        "attribution": attribution,
        "credit_line": f"{attribution} - {license_name} via {candidate.get('provider', 'archive')}",
        "scene_id": scene.get("scene_id", ""),
        "visual_type": scene.get("visual_type", "archive"),
        "provider": candidate.get("provider", ""),
        "query": query,
        "width": width,
        "height": height,
        "phash": signature,
        "sha256": file_hash,
        "tier": (
            "primary"
            if candidate["license"] in ("public domain", "cc0", "us federal work")
            else "secondary"
        ),
    }


def fetch_scene_images(
    runs_dir: str, video_id: str, cfg: dict | None = None, limit: int = 10, timeout: int = 60
) -> dict:
    """Resolve one licensed image per scene, mapped by scene_id.

    Tries each configured provider in turn. Scenes that already have an asset
    are left alone, so a rerun only fills gaps. A scene with no usable
    candidate from any provider is marked ``missing``; it never gets a
    different period's image to fill the slot.
    """
    from . import scenes as scenes_mod  # avoid circular import

    visuals_cfg = (cfg or {}).get("visuals") or {}
    min_width = int(visuals_cfg.get("min_width") or MIN_WIDTH)
    min_height = int(visuals_cfg.get("min_height") or MIN_HEIGHT)
    min_distance = int(visuals_cfg.get("min_hash_distance") or MIN_HASH_DISTANCE)
    attempts_cap = int(visuals_cfg.get("max_downloads_per_scene") or MAX_DOWNLOADS_PER_SCENE)
    window = visuals_cfg.get("history_window")
    window = HISTORY_WINDOW if window is None else int(window)
    providers = configured_providers(cfg)

    manifest = scenes_mod.load_manifest(runs_dir, video_id)
    if not manifest:
        raise PipelineError(f"scene manifest missing for {video_id}; run: scenes {video_id}")
    vdir = os.path.join(runs_dir, video_id)
    assets = _load_assets(vdir)
    used = [asset.get("phash") for asset in assets if asset.get("phash")]
    used += _history_signatures(runs_dir, video_id, window)
    seen_files: set[str] = set()
    selected: list[dict] = []
    missing: list[str] = []

    for scene in manifest.get("scenes") or []:
        if scene.get("asset"):
            continue
        queries = [query for query in (scene.get("visual_queries") or []) if query]
        if not queries and scene.get("visual_query"):
            queries = [scene["visual_query"]]
        resolved = None
        for query in queries:
            if resolved:
                break
            for provider in providers:
                try:
                    candidates = provider.search(query, limit=limit)
                except PipelineError:
                    continue
                ranked = rank_candidates(
                    candidates, scene.get("subject", ""), min_width, min_height
                )
                for candidate in ranked[:attempts_cap]:
                    file_key = candidate.get("file_sha1") or candidate.get("url", "")
                    if file_key in seen_files:
                        continue
                    prefix = os.path.join(
                        vdir, "images", f"{scene.get('scene_id', 'SC')}_{provider.name}"
                    )
                    try:
                        path = provider.download(candidate, prefix, timeout=timeout)
                    except PipelineError as exc:
                        scene["asset_error"] = str(exc)[:300]
                        seen_files.add(file_key)
                        continue
                    if not (candidate.get("width") and candidate.get("height")):
                        # Provider could not report a pixel size: enforce the
                        # resolution policy on the real file before accepting.
                        actual_width, actual_height = image_dimensions(path)
                        if (
                            actual_width < min_width
                            or actual_height < min_height
                            or actual_width / max(actual_height, 1) < 1.2
                        ):
                            scene["asset_error"] = (
                                f"downloaded image {actual_width}x{actual_height} "
                                f"below {min_width}x{min_height} or too tall"
                            )
                            os.remove(path)
                            seen_files.add(file_key)
                            continue
                    signature = image_signature(path)
                    if any(hash_distance(signature, other) < min_distance for other in used):
                        os.remove(path)
                        seen_files.add(file_key)
                        continue
                    resolved = _asset_for_scene(scene, candidate, query, path, signature)
                    seen_files.add(file_key)
                    break
        if not resolved:
            scene["asset_status"] = "missing"
            missing.append(scene.get("scene_id", ""))
            continue
        scene["asset"] = resolved["path"]
        scene["asset_status"] = "selected"
        scene["visual_query"] = resolved["query"]
        scene.pop("asset_error", None)
        scene["provider"] = resolved["provider"]
        assets.append(resolved)
        used.append(resolved["phash"])
        selected.append(resolved)

    write_assets(runs_dir, video_id, assets)
    scenes_mod.save_manifest(runs_dir, video_id, manifest)
    return {
        "selected": selected,
        "missing": missing,
        "scene_count": len(manifest.get("scenes") or []),
    }
