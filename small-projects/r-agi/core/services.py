"""Engine construction, in one place, behind one object.

Before P1 :class:`core.brain.Brain` built ten engines in its own ``__init__`` and
handed each one to the next through ``self``. That worked, but it meant the
construction order lived in a 90-line constructor and every handler reached
back into the brain for its collaborators.

:class:`Services` is that graph as data. ``Brain`` owns one instance and the
router reads from it; nothing else changed. The construction order below is the
pre-P1 order deliberately: ``Personality`` needs the persisted sarcasm level,
``ConversationEngine`` and ``ResponseEngine`` need the personality, and the
semantic pipeline needs the engines, so any reordering would be a behaviour
change rather than a refactor.

Two helpers live here rather than in the router because they are answers about
stored data, not about routing: :meth:`Services.active_document` and
:meth:`Services.saved_name`.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import config
from core.context import ConversationContext
from core.context_state import ContextSnapshotStore
from core.feedback import FeedbackStore
from core.gaps import GapStore
from core.memory import MemoryManager
from core.personality import Personality
from core.response_engine import ResponseEngine
from core.semantics import SemanticPipeline, SemanticServices
from database.database import Database, DocumentRecord
from engines.commands import CommandRouter
from engines.conversation import ConversationEngine
from engines.facts import FactEngine
from engines.knowledge import CURATED_ENTRIES, KnowledgeEngine
from engines.knowledge_graph import KnowledgeGraph
from engines.knowledge_overrides import apply_overrides
from engines.knowledge_packs import apply_packs
from engines.mathematics import MathEngine
from engines.reasoning import ReasoningEngine
from engines.relations import RelationshipEngine
from features.codeintel import CodeintelService
from features.diagnostics import Diagnostics
from features.documents import DocumentReader

__all__ = ["Services", "MAX_CORPUS_DOCUMENTS"]

logger = logging.getLogger(__name__)

#: Ceiling on how many documents one cross-document question reads.
MAX_CORPUS_DOCUMENTS = 15

_NAME_PATTERN = re.compile(
    r"\bmy name is\s+([A-Za-z][A-Za-z'\-]{0,40})", re.IGNORECASE
)


class _SummaryHook:
    """Late-bound callable for the pipeline's own conversation summary.

    ``SemanticServices`` needs a summary function, and the only implementation
    is a method on the pipeline that is being constructed. Binding through this
    hook keeps the dependency one-directional instead of storing a half-built
    object on the brain.
    """

    __slots__ = ("pipeline",)

    def __init__(self) -> None:
        self.pipeline: SemanticPipeline | None = None

    def __call__(self, context: ConversationContext) -> str:
        if self.pipeline is None:  # pragma: no cover - build order guarantees it
            raise RuntimeError("conversation summary used before the pipeline existed")
        return self.pipeline.conversation_summary(context)


@dataclass(slots=True)
class Services:
    """Every long-lived collaborator one brain needs."""

    database: Database
    knowledge: KnowledgeEngine
    graph: KnowledgeGraph
    relations: RelationshipEngine
    reasoning: ReasoningEngine
    analyst: CodeintelService
    flags: dict[str, bool]
    #: U4/U5 stores. Both are convenience surfaces: neither can change an answer.
    snapshots: ContextSnapshotStore
    feedback: FeedbackStore
    gaps: GapStore
    facts: FactEngine
    math: MathEngine
    memory: MemoryManager
    documents: DocumentReader
    diagnostics: Diagnostics
    personality: Personality
    conversation: ConversationEngine
    responses: ResponseEngine
    semantics: SemanticPipeline
    commands: CommandRouter
    plot_dir: Path
    theme: str
    document_citations: bool

    @classmethod
    def build(cls, database: Database, *, plot_dir: Path | None = None) -> Services:
        """Construct the engine graph in the pre-P1 order."""

        math = MathEngine()
        # User packs are optional and additive: a missing directory is "no packs",
        # and a pack that fails validation is skipped whole and reported, never
        # applied halfway. Curated keys cannot be replaced by a pack.
        # A pack the user disabled from the Knowledge page is simply not read; its
        # file stays on disk, so re-enabling is the same code path in reverse.
        disabled_packs = {
            record.path
            for record in database.list_pack_files()
            if not record.enabled
        }
        pack_entries, pack_problems = apply_packs(
            CURATED_ENTRIES, config.KNOWLEDGE_PACK_DIR, disabled=disabled_packs
        )
        if pack_problems:
            logger.warning(
                "skipped %d knowledge pack problem(s): %s",
                len(pack_problems),
                "; ".join(pack_problems),
            )
        # The graph is built before the engine because the retriever consults it
        # for one thing only: a curated edge may settle a near-tie between a
        # topic and the broader host that shares its words.
        graph = KnowledgeGraph()
        flags = config.feature_flags(database)
        # Overrides are applied last: a curated body, then validated packs, then a
        # user override naming a key that already exists. Removal is therefore just
        # "stop applying it", and the curated text is untouched underneath.
        overrides = database.list_overrides()
        entries = apply_overrides(pack_entries, overrides)
        knowledge = KnowledgeEngine(
            entries=entries,
            pack_problems=pack_problems,
            graph=graph,
            specificity_tiebreak=flags.get("specificity_tiebreak", True),
            coverage_rescue=flags.get("coverage_rescue", True),
        )
        relations = RelationshipEngine(
            graph, knowledge, enabled=flags.get("relations", True)
        )
        facts = FactEngine()
        # Built once: forward chaining over the curated graph is bounded and its
        # result is a fixed point, so re-deriving per turn would only cost time.
        reasoning = ReasoningEngine(
            graph, facts, enabled=flags.get("reasoning", True)
        )
        # The analyst is lazy: it only parses the repository when the chat asks for
        # patch text, and then reuses that one read-only analysis.
        analyst = CodeintelService(config.PROJECT_ROOT)
        memory = MemoryManager(database)
        documents = DocumentReader()
        diagnostics = Diagnostics()

        level = database.get_int("sarcasm_level", 3)
        personality = Personality(level)
        conversation = ConversationEngine(personality, knowledge)
        responses = ResponseEngine(personality)

        summary = _SummaryHook()
        semantics = SemanticPipeline(
            SemanticServices(
                facts=facts,
                knowledge=knowledge,
                documents=documents,
                memory=memory,
                math=math,
                diagnostics_snapshot=lambda: diagnostics.snapshot(database.stats()),
                active_document=lambda context: cls.active_document(
                    database, context
                ),
                document_records=lambda: database.list_documents(
                    limit=MAX_CORPUS_DOCUMENTS
                ),
                conversation_summary=summary,
            ),
            facts=facts,
            knowledge=knowledge,
        )
        summary.pipeline = semantics

        return cls(
            database=database,
            knowledge=knowledge,
            graph=graph,
            relations=relations,
            reasoning=reasoning,
            analyst=analyst,
            flags=flags,
            snapshots=ContextSnapshotStore(
                database, enabled=flags.get("context_persistence", True)
            ),
            feedback=FeedbackStore(database, enabled=flags.get("feedback", True)),
            gaps=GapStore(database),
            facts=facts,
            math=math,
            memory=memory,
            documents=documents,
            diagnostics=diagnostics,
            personality=personality,
            conversation=conversation,
            responses=responses,
            semantics=semantics,
            commands=CommandRouter(),
            plot_dir=Path(plot_dir or config.PLOT_DIR),
            theme=str(database.get_preference("theme", "dark")),
            document_citations=database.get_bool("document_citations", True),
        )

    # -- stored-data helpers ----------------------------------------------
    @staticmethod
    def active_document(
        database: Database, context: ConversationContext
    ) -> DocumentRecord | None:
        """The conversation's document, falling back to the newest import."""

        if context.active_document_id:
            record = database.get_document(context.active_document_id)
            if record is not None:
                return record
        documents = database.list_documents(limit=1)
        if documents:
            context.active_document_id = documents[0].id
            context.active_document_name = documents[0].name
            return documents[0]
        return None

    def saved_name(self) -> str | None:
        """The name the user asked to be called, if memory holds one."""

        try:
            facts = self.database.search_memories("name", limit=10)
        except Exception:  # noqa: BLE001 - non-critical flourish
            return None
        for fact in facts:
            match = _NAME_PATTERN.search(fact.fact)
            if match:
                return match.group(1).strip(" .,!")
        return None

    @staticmethod
    def note_name(context: ConversationContext, fact: str) -> None:
        """Remember a ``my name is X`` fact for this conversation."""

        match = _NAME_PATTERN.search(fact)
        if match:
            context.user_name = match.group(1).strip(" .,!")

    def stats(self) -> dict[str, Any]:
        return self.database.stats()
