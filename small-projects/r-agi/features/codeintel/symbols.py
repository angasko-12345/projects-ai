"""A read-only AST index: symbols, imports, calls and body digests.

Nothing is imported or executed. ``ast.parse`` only, so analysing a repository
can never run its code. A file that does not parse is kept in the index with its
error, because silently dropping it would make the architecture report wrong.
"""

from __future__ import annotations

import ast
import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from features.codeintel.discover import ModuleFile

__all__ = [
    "MIN_DUPLICATE_STATEMENTS",
    "ModuleIndex",
    "Symbol",
    "index_file",
    "index_files",
]

#: Bodies with fewer statements than this are not compared: an empty body or a
#: one-line getter is not duplication worth reporting.
MIN_DUPLICATE_STATEMENTS = 3


@dataclass(frozen=True, slots=True)
class Symbol:
    """One definition, with the line range it occupies."""

    name: str
    kind: str
    module: str
    lineno: int
    end_lineno: int
    parent: str = ""

    @property
    def is_public(self) -> bool:
        return not self.name.startswith("_")

    @property
    def qualified(self) -> str:
        return f"{self.module}:{self.parent}.{self.name}" if self.parent else f"{self.module}:{self.name}"


@dataclass(frozen=True, slots=True)
class ModuleIndex:
    """Everything the analyser knows about one file, without executing it."""

    relative: str
    package: str
    is_test: bool
    symbols: tuple[Symbol, ...] = ()
    imports: tuple[str, ...] = ()
    call_names: tuple[str, ...] = ()
    referenced_names: tuple[str, ...] = ()
    digests: tuple[tuple[str, str, int], ...] = ()
    docstring: str = ""
    error: str = ""
    source_path: Path | None = field(default=None, repr=False, compare=False)
    _by_name: dict[str, Symbol] = field(default_factory=dict, repr=False, compare=False)

    def symbol(self, name: str) -> Symbol | None:
        return self._by_name.get(name)

    def source(self) -> str:
        """The file's text, read on demand and never modified."""

        if self.source_path is None:
            raise OSError(f"no source path recorded for {self.relative}")
        return self.source_path.read_text(encoding="utf-8")

    def public_definitions(self) -> tuple[Symbol, ...]:
        return tuple(
            symbol
            for symbol in self.symbols
            if symbol.is_public and not symbol.parent and symbol.kind in {"class", "function"}
        )


def _digest(node: ast.AST) -> str:
    """A stable hash of a body, independent of names' positions and comments."""

    dumped = ast.dump(node, include_attributes=False)
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()[:16]


def index_file(module: ModuleFile) -> ModuleIndex:
    try:
        source = module.path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return ModuleIndex(module.relative, module.package, module.is_test, error=str(error))
    try:
        tree = ast.parse(source, filename=module.relative)
    except SyntaxError as error:
        return ModuleIndex(
            module.relative,
            module.package,
            module.is_test,
            error=f"SyntaxError line {error.lineno}: {error.msg}",
        )

    symbols: list[Symbol] = []
    imports: list[str] = []
    calls: list[str] = []
    referenced: list[str] = []
    digests: list[tuple[str, str, int]] = []
    by_name: dict[str, Symbol] = {}

    def add(node: ast.AST, kind: str, parent: str = "") -> None:
        name = getattr(node, "name", "")
        end = getattr(node, "end_lineno", None) or getattr(node, "lineno", 0)
        symbol = Symbol(
            name=name,
            kind=kind,
            module=module.relative,
            lineno=getattr(node, "lineno", 0),
            end_lineno=end,
            parent=parent,
        )
        symbols.append(symbol)
        if not parent:
            by_name.setdefault(name, symbol)
        body = getattr(node, "body", None)
        if body and len(body) >= MIN_DUPLICATE_STATEMENTS:
            digests.append(
                (
                    symbol.qualified,
                    _digest(ast.Module(body=body, type_ignores=[])),
                    len(body),
                )
            )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:  # relative import; resolve nothing without the package
                base = "." * node.level + base
            if base:
                imports.append(base)
            for alias in node.names:
                if base and alias.name != "*":
                    imports.append(f"{base}.{alias.name}")
        elif isinstance(node, ast.Call):
            function = node.func
            if isinstance(function, ast.Name):
                calls.append(function.id)
            elif isinstance(function, ast.Attribute):
                calls.append(function.attr)
        elif isinstance(node, ast.Name):
            referenced.append(node.id)
        elif isinstance(node, ast.Attribute):
            referenced.append(node.attr)

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            add(node, "class")
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(child, "method", parent=node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(node, "function")

    return ModuleIndex(
        relative=module.relative,
        package=module.package,
        is_test=module.is_test,
        symbols=tuple(sorted(symbols, key=lambda symbol: (symbol.lineno, symbol.name))),
        imports=tuple(dict.fromkeys(imports)),
        call_names=tuple(dict.fromkeys(calls)),
        referenced_names=tuple(dict.fromkeys(referenced)),
        digests=tuple(sorted(digests)),
        docstring=(ast.get_docstring(tree) or "").strip(),
        source_path=module.path,
        _by_name=by_name,
    )


def index_files(modules: tuple[ModuleFile, ...]) -> tuple[ModuleIndex, ...]:
    return tuple(index_file(module) for module in modules)
