"""Shared test support: async-mock factories and a cached git template.

Async-mock factories replace the eager ``MagicMock(return_value=<coroutine>)``
pattern, which creates one coroutine object at mock-setup time: it warns
``never awaited`` when the awaited path is not taken, and raises if the same
coroutine object is ever awaited twice. ``AsyncMock`` creates a fresh
coroutine per call instead.

``make_git_repo`` copies a per-process cached template ``.git`` (``git init``
plus identity config plus one empty commit on ``main``) instead of spawning
``git init``/``git config`` subprocesses for every fixture repo. Tests that
assert on a repo's own history keep their real ``git init``.
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from unittest.mock import AsyncMock


async def _awaited(value):
    return value


def async_returning(value, **kwargs):
    return AsyncMock(return_value=value, **kwargs)


def async_sequence(values, **kwargs):
    return AsyncMock(side_effect=list(values), **kwargs)


def async_fn(value):
    async def fn(*args, **kwargs):
        return value

    return fn


_template_lock = threading.Lock()
_template_git: Path | None = None


def _git_template() -> Path:
    """The cached template ``.git`` directory, built once per process."""
    global _template_git
    with _template_lock:
        if _template_git is None:
            directory = tempfile.mkdtemp(prefix="agentops-git-template-")
            atexit.register(shutil.rmtree, directory, ignore_errors=True)
            env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
            for command in (
                ["git", "init", "-q", "-b", "main"],
                ["git", "config", "user.email", "test@example.invalid"],
                ["git", "config", "user.name", "Test"],
                ["git", "commit", "-q", "--allow-empty", "-m", "init"],
            ):
                subprocess.run(command, cwd=directory, check=True, env=env, capture_output=True)
            _template_git = Path(directory) / ".git"
        return _template_git


def make_git_repo(dest=None) -> Path:
    """Create a valid git repo by copying the cached template's ``.git``.

    ``dest`` (created if missing) must not hold a ``.git`` already; with no
    ``dest`` a fresh temporary directory becomes the repo. The caller owns
    cleanup of the returned directory, as with a ``tempfile.mkdtemp`` repo.
    """
    template = _git_template()
    repo = Path(tempfile.mkdtemp(prefix="agentops-git-repo-")) if dest is None else Path(dest)
    repo.mkdir(parents=True, exist_ok=True)
    shutil.copytree(template, repo / ".git")
    return repo
