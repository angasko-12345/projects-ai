"""Local storage policy shared by every Windows entrypoint.

The project is allowed to write only under its own tree and under
``D:\\tmp\\small-model-fleet``. Anything else must fail closed *before* a file is
created, because the usual failure mode is silent: Python's default temp dir,
pip's cache and Hugging Face's cache all live on ``C:`` unless redirected.

Nothing in this module touches the filesystem until a path has passed the
lexical checks. That matters for the tests: constructing a rejected ``C:`` path
must not stat it.
"""

from __future__ import annotations

import os
import shutil
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS_ROOT = r"D:\tmp\small-model-fleet"

ENV_VARS = (
    "TEMP",
    "TMP",
    "TMPDIR",
    "SMF_TMP",
    "PIP_CACHE_DIR",
    "UV_CACHE_DIR",
    "HF_HOME",
    "HF_HUB_CACHE",
    "HF_DATASETS_CACHE",
    "TRANSFORMERS_CACHE",
    "TORCH_HOME",
    "XDG_CACHE_HOME",
    "PYTHONPYCACHEPREFIX",
)


class StorageViolation(RuntimeError):
    """Raised when a path would escape the approved D: roots."""


def is_windows() -> bool:
    return os.name == "nt"


def _lexical(path: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(path)))


def _reject_foreign_drive(path: str) -> None:
    if not is_windows():
        return
    drive, _tail = os.path.splitdrive(path)
    if path.startswith("\\\\") or path.startswith("//"):
        raise StorageViolation(f"UNC path is not allowed: {path}")
    if drive and drive.upper() != "D:":
        raise StorageViolation(f"only D: is allowed locally, got {drive}: {path}")


def windows_root() -> str:
    """The one approved local temp/cache root."""
    return os.environ.get("SMF_TMP") or WINDOWS_ROOT


def approved_roots() -> list[str]:
    if is_windows():
        return [WINDOWS_ROOT]
    return [os.environ.get("SMF_TMP") or ("/kaggle/working" if os.path.isdir("/kaggle") else "/tmp")]


def _is_under(path: str, root: str) -> bool:
    try:
        common = os.path.commonpath([os.path.normcase(path), os.path.normcase(root)])
    except ValueError:
        return False
    return common == os.path.normcase(root)


def assert_under(path: str, roots=None, *, strict: bool = False, purpose: str = "path") -> str:
    """Validate ``path`` against the approved roots and return its normal form.

    The check is lexical first so a ``C:`` path is rejected without being
    touched. Symlinks are resolved only after the lexical check passes, which
    means realpath never runs on a forbidden drive.
    """
    p = _lexical(path)
    _reject_foreign_drive(p)
    candidates = [_lexical(r) for r in (roots if roots is not None else approved_roots())]
    for root in candidates:
        if strict and p == root:
            continue
        if _is_under(p, root):
            real_p = os.path.realpath(p)
            real_root = os.path.realpath(root)
            if _is_under(real_p, real_root) and not (strict and real_p == real_root):
                return p
    raise StorageViolation(
        f"{purpose} is outside the approved roots ({', '.join(candidates)}): {p}"
    )


def is_approved(path: str, roots=None) -> bool:
    try:
        assert_under(path, roots)
        return True
    except StorageViolation:
        return False


def assert_local_drive(path: str, purpose: str = "path") -> str:
    """Reject a path on a forbidden local drive without requiring it to be a cache.

    Used for the Kaggle credential directory, which is read-only and lives
    outside the temp root by design but must still stay on D:.
    """
    p = _lexical(path)
    _reject_foreign_drive(p)
    return p


def require_temp_root() -> str:
    """Return the approved temp root, creating it if needed."""
    root = windows_root() if is_windows() else approved_roots()[0]
    root = assert_under(root, approved_roots(), purpose="temp root")
    os.makedirs(root, exist_ok=True)
    return root


def temp_path(*parts: str) -> str:
    path = os.path.join(require_temp_root(), *parts)
    return assert_under(path, approved_roots(), purpose="temp path")


def cache_dir(name: str) -> str:
    """Default cache directory for a local tool.

    On Windows this is always under ``D:\\tmp\\small-model-fleet``. On Kaggle it
    keeps the historical ``/root/.cache`` location, which is remote storage and
    subject to the container's disk, not the host's ``C:`` rule.
    """
    if is_windows():
        path = temp_path(name)
        os.makedirs(path, exist_ok=True)
        return path
    if os.environ.get("SMF_TMP"):
        path = os.path.join(require_temp_root(), name)
        os.makedirs(path, exist_ok=True)
        return path
    if os.path.isdir("/kaggle"):
        path = f"/root/.cache/{name}"
    else:
        path = os.path.join(os.environ.get("TMPDIR") or "/tmp", name)
    os.makedirs(path, exist_ok=True)
    return path


def safe_rmtree(path: str) -> None:
    """Recursively delete a directory only when it is safely inside the temp root.

    ``strict`` forbids deleting the root itself, and the realpath check catches a
    symlink that points out of the approved tree.
    """
    root = require_temp_root()
    target = assert_under(path, [root], strict=True, purpose="delete target")
    if os.path.islink(target):
        raise StorageViolation(f"refusing to delete a symlink: {target}")
    shutil.rmtree(target)


def configure_local_env(root: str | None = None) -> dict:
    """Point every cache/temp variable at the D: root and return the mapping.

    On non-Windows this is a no-op: Kaggle's kernel already runs in a disposable
    container, and redirecting its caches into ``/kaggle/working`` would fill the
    output quota.
    """
    if not is_windows():
        return {name: os.environ.get(name, "") for name in ENV_VARS}

    base = assert_under(root or windows_root(), approved_roots(), purpose="SMF_TMP")
    layout = {
        "SMF_TMP": base,
        "TEMP": os.path.join(base, "tmp"),
        "TMP": os.path.join(base, "tmp"),
        "TMPDIR": os.path.join(base, "tmp"),
        "PIP_CACHE_DIR": os.path.join(base, "pip-cache"),
        "UV_CACHE_DIR": os.path.join(base, "uv-cache"),
        "HF_HOME": os.path.join(base, "hf"),
        "HF_HUB_CACHE": os.path.join(base, "hf", "hub"),
        "HF_DATASETS_CACHE": os.path.join(base, "hf", "datasets"),
        "TRANSFORMERS_CACHE": os.path.join(base, "hf", "transformers"),
        "TORCH_HOME": os.path.join(base, "torch"),
        "XDG_CACHE_HOME": os.path.join(base, "xdg"),
        "PYTHONPYCACHEPREFIX": os.path.join(base, "pycache"),
    }
    for path in layout.values():
        os.makedirs(path, exist_ok=True)
    os.environ.update(layout)
    return layout


def check_environment() -> dict:
    """Validate any cache variable that is already set.

    Unset variables are fine: entrypoints call :func:`configure_local_env`
    before they create anything. A variable pointing off-drive is not fine.
    """
    problems = []
    for name in ENV_VARS:
        value = os.environ.get(name)
        if not value:
            continue
        if not os.path.isabs(value):
            problems.append(f"{name} is not absolute: {value}")
            continue
        if not is_approved(value):
            problems.append(f"{name} escapes the approved roots: {value}")
    if problems:
        raise StorageViolation("; ".join(problems))
    return {name: os.environ.get(name, "") for name in ENV_VARS}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--check" in argv:
        try:
            check_environment()
        except StorageViolation as exc:
            print(f"FAIL {exc}")
            return 1
        print("ok: configured cache paths are inside the approved roots")
        return 0
    mapping = configure_local_env()
    for key in ENV_VARS:
        print(f"{key}={mapping.get(key, '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
