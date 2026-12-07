"""Offline-first guard (plan §3.1).

R-AGI must work with the network unplugged: no HTTP client, no telemetry sink, no
remote inference SDK in production code. These tests scan the imports statically
rather than trying to intercept sockets, so they cannot be fooled by a lazily
imported dependency.

Optional speech packages (`vosk`, `sounddevice`) are local: Vosk loads a model
directory the user supplies and never contacts a server.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION = ("core", "engines", "features", "interface", "database")
ROOT_FILES = ("config.py", "main.py")

#: Modules that would mean the app can talk to a network service.
NETWORK_MODULES = {
    "socket",
    "ssl",
    "http",
    "urllib",
    "urllib3",
    "requests",
    "httpx",
    "aiohttp",
    "ftplib",
    "smtplib",
    "telnetlib",
    "xmlrpc",
    "websockets",
}

#: Import names that would mean bundled inference or a vector store.
INFERENCE_MODULES = {
    "torch",
    "tensorflow",
    "transformers",
    "onnxruntime",
    "sentence_transformers",
    "openai",
    "anthropic",
    "chromadb",
    "faiss",
    "pinecone",
    "langchain",
    "llama_index",
    "spacy",
    "nltk",
    "gensim",
}


def _production_files() -> list[Path]:
    files = [
        path
        for package in PRODUCTION
        for path in sorted((PROJECT_ROOT / package).rglob("*.py"))
        if "__pycache__" not in path.parts
    ]
    files += [PROJECT_ROOT / name for name in ROOT_FILES]
    return files


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_no_network_imports_in_production_code() -> None:
    offenders: list[str] = []
    for path in _production_files():
        found = _imported_modules(path) & NETWORK_MODULES
        if found:
            offenders.append(f"{path.relative_to(PROJECT_ROOT)}: {sorted(found)}")
    assert offenders == [], offenders


def test_no_inference_or_vector_store_dependencies() -> None:
    offenders: list[str] = []
    for path in _production_files():
        found = _imported_modules(path) & INFERENCE_MODULES
        if found:
            offenders.append(f"{path.relative_to(PROJECT_ROOT)}: {sorted(found)}")
    assert offenders == [], offenders


def test_requirements_declare_no_inference_or_network_package() -> None:
    text = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
    declared = {
        line.split("#", 1)[0].split(">=")[0].split("==")[0].split("<")[0].strip().lower()
        for line in text.splitlines()
        if line.split("#", 1)[0].strip()
    }
    assert declared & (NETWORK_MODULES | INFERENCE_MODULES) == set(), declared


def test_evaluation_datasets_contain_no_urls() -> None:
    """Datasets must be authored offline examples, not scraped content."""

    manifest = json.loads(
        (PROJECT_ROOT / "evaluation" / "datasets" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    for spec in manifest["suites"].values():
        path = PROJECT_ROOT / spec["file"]
        text = path.read_text(encoding="utf-8")
        assert "http://" not in text and "https://" not in text, path.name
