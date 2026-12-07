"""Which files the Codebase Archaeologist is allowed to look at.

The allow-list is the whole safety model on the read side: only ``*.py`` files
inside named source roots, never ``data/``, never a virtual environment, never
anything outside the repository the analyst was pointed at.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

__all__ = ["ALLOWED_ROOTS", "Discovery", "ModuleFile", "SKIP_DIRS", "discover"]

#: Directories that may contain Python source. Anything else is ignored, so a
#: stray script in the repository root cannot widen the analysis by accident.
ALLOWED_ROOTS: tuple[str, ...] = (
    "core",
    "database",
    "engines",
    "evaluation",
    "features",
    "interface",
    "scripts",
    "tests",
    "tools",
)

#: Never walked, even inside an allowed root.
SKIP_DIRS = frozenset(
    {".git", ".venv", "venv", "__pycache__", "data", "plots", "docs", "node_modules"}
)


@dataclass(frozen=True, slots=True)
class ModuleFile:
    """One source file, addressed by a repository-relative POSIX path."""

    path: Path
    relative: str
    package: str
    is_test: bool


@dataclass(frozen=True, slots=True)
class Discovery:
    """The analysed set, in a deterministic order."""

    root: Path
    modules: tuple[ModuleFile, ...] = ()
    ignored_roots: tuple[str, ...] = ()

    def by_package(self) -> dict[str, ModuleFile]:
        return {module.package: module for module in self.modules}


def _package_for(relative: str) -> str:
    return relative[: -len(".py")].replace("/", ".").removesuffix(".__init__")


def discover(root: str | Path, *, include_tests: bool = True) -> Discovery:
    """Every analysed module under ``root``, sorted.

    Raises ``ValueError`` when ``root`` is not a directory: a missing path is a
    mistake worth reporting, not an empty repository worth analysing.
    """

    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"not a directory: {base}")
    modules: list[ModuleFile] = []
    ignored: list[str] = []
    for name in ALLOWED_ROOTS:
        candidate = base / name
        if not candidate.is_dir():
            continue
        if name == "tests" and not include_tests:
            ignored.append(name)
            continue
        for path in sorted(candidate.rglob("*.py"), key=lambda item: item.as_posix()):
            parts = path.relative_to(base).parts
            if any(part in SKIP_DIRS for part in parts):
                continue
            relative = path.relative_to(base).as_posix()
            modules.append(
                ModuleFile(
                    path=path,
                    relative=relative,
                    package=_package_for(relative),
                    is_test=parts[0] == "tests",
                )
            )
    modules.sort(key=lambda module: module.relative)
    return Discovery(root=base.resolve(), modules=tuple(modules), ignored_roots=tuple(ignored))
