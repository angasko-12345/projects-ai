"""The Codebase Archaeologist: a read-only analyst for one repository.

It parses Python source with :mod:`ast` (never importing it), builds the
in-repository import graph, reports cycles, classes and call paths, and labels
every judgement as either definite or heuristic. It writes only under
``data/codeintel/`` and its report is byte-identical across runs.
"""

from __future__ import annotations

from features.codeintel.discover import ALLOWED_ROOTS, Discovery, ModuleFile, discover
from features.codeintel.heuristics import Finding, find
from features.codeintel.impact import Impact, impact_of
from features.codeintel.imports import ImportGraph, build_graph, cycle_is_real, find_cycles
from features.codeintel.proposals import proposal_text, proposals_for
from features.codeintel.relations import CallEdge, ModuleStructure, call_edges, structure
from features.codeintel.report import CodeReport, build_report, report_json
from features.codeintel.service import Analysis, CodeintelService
from features.codeintel.symbols import ModuleIndex, Symbol, index_file, index_files

__all__ = [
    "ALLOWED_ROOTS",
    "Analysis",
    "CallEdge",
    "CodeReport",
    "CodeintelService",
    "Discovery",
    "Finding",
    "Impact",
    "ImportGraph",
    "ModuleFile",
    "ModuleIndex",
    "ModuleStructure",
    "Symbol",
    "build_graph",
    "build_report",
    "call_edges",
    "cycle_is_real",
    "discover",
    "find",
    "find_cycles",
    "impact_of",
    "index_file",
    "index_files",
    "proposal_text",
    "proposals_for",
    "report_json",
    "structure",
]
