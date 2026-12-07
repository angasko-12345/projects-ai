"""Deterministic semantic understanding for R-AGI.

Layers, bottom-up:

* ``types``      - the structured representation
* ``lexicon``    - closed classes and domain vocabulary
* ``tokens``     - tokenizer
* ``resolve``    - entity/concept index
* ``parser``     - compositional parser (tokens -> requests)
* ``dialogue``   - reference resolution and conversation state
* ``capabilities`` - what the assistant can and cannot do
* ``execute``    - runs requests against the existing engines
* ``compose``    - renders structured outcomes
* ``pipeline``   - the facade the brain calls

Nothing here uses a model, a network or a stored weight.
"""

from core.semantics.compose import ResponseComposer
from core.semantics.dialogue import DialogueManager, DialogueState
from core.semantics.execute import SemanticExecutor, SemanticServices
from core.semantics.parser import SemanticParser, split_clauses
from core.semantics.pipeline import SemanticPipeline, SemanticReply
from core.semantics.resolve import EntityIndex, Term
from core.semantics.tokens import tokenize
from core.semantics.types import (
    Constraint,
    Execution,
    Mention,
    Operation,
    Outcome,
    OutputFormat,
    Polarity,
    QuestionType,
    Request,
    Requirement,
    ResolvedFrame,
    ResolvedRequest,
    SemanticFrame,
    SourceRef,
    Status,
)

__all__ = [
    "Constraint",
    "DialogueManager",
    "DialogueState",
    "EntityIndex",
    "Execution",
    "Mention",
    "Operation",
    "Outcome",
    "OutputFormat",
    "Polarity",
    "QuestionType",
    "Request",
    "Requirement",
    "ResolvedFrame",
    "ResolvedRequest",
    "ResponseComposer",
    "SemanticExecutor",
    "SemanticFrame",
    "SemanticParser",
    "SemanticPipeline",
    "SemanticReply",
    "SemanticServices",
    "SourceRef",
    "Status",
    "Term",
    "split_clauses",
    "tokenize",
]
