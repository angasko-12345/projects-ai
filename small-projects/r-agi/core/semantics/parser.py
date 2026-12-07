"""Compositional parser: tokens -> clauses -> structured requests.

The parser works in stages:

1. tokenise and split the message into clauses, using lookahead to decide whether
   a conjunction starts a new clause or continues an entity list;
2. identify the operation from an action verb, a question word, a comparative or
   the shape of the clause;
3. collect domains/attributes, kind nouns, comparisons, constraints, output
   format, polarity and temporal references from token categories;
4. resolve entity spans with longest-match against the curated index;
5. score the result and attach references that need dialogue to resolve.

There is no whole-sentence pattern table here: every decision is made from token
categories and local structure, which is what makes the same grammar handle
phrasings that were never written down.
"""

from __future__ import annotations

import re
from dataclasses import replace

from core.semantics import lexicon
from core.semantics.resolve import EntityIndex
from core.semantics.tokens import Token, join, tokenize
from core.semantics.types import (
    Constraint,
    Mention,
    Operation,
    OutputFormat,
    Polarity,
    QuestionType,
    Request,
    Requirement,
    SemanticFrame,
)
from engines.facts import FactEngine, known_units

_CLAUSE_END = {".", "?", "!", ";"}
_CONNECTORS = {"and", "but", "also", "then", "plus"}
_SEQUENCE_WORDS = {"then", "next", "afterwards", "finally"}
_DOMAIN_BY_TRIGGER: dict[str, str] = {}
for _domain, _triggers in lexicon.DOMAIN_TRIGGERS.items():
    for _trigger in _triggers:
        _DOMAIN_BY_TRIGGER.setdefault(_trigger, _domain)

_UNIT_WORDS = frozenset(known_units())
_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_NUMBER = re.compile(r"^-?\d+(?:[.,]\d+)?$")


def _number(text: str) -> float | None:
    cleaned = text.replace(",", "")
    if not _NUMBER.match(cleaned):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _word_tokens(tokens: list[Token]) -> list[Token]:
    return [token for token in tokens if token.kind != "punct"]


def _singular(word: str) -> str:
    """Fold a plural trigger to its dictionary form (populations -> population)."""

    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("es") and word[:-2] in lexicon.ATTRIBUTE_TRIGGERS:
        return word[:-2]
    if word.endswith("s") and len(word) > 3:
        return word[:-1]
    return word


def _starts_clause(rest: list[Token]) -> bool:
    """True when the tokens after a conjunction open a new request."""

    words = [token.lower for token in _word_tokens(rest)]
    position = 0
    while position < len(words) and words[position] in {
        "then",
        "also",
        "plus",
        "please",
        "and",
    }:
        position += 1
    if position >= len(words):
        return False
    first = words[position]
    following = words[position + 1] if position + 1 < len(words) else ""

    if first in lexicon.QUESTION_WORDS:
        if following == "about":
            return True
        return (
            following in lexicon.AUXILIARIES
            or following in lexicon.VERB_OPERATIONS
            or following in lexicon.SUPERLATIVES
            or following in lexicon.COMPARATIVES
        )
    if first in lexicon.VERB_OPERATIONS or first in lexicon.UNSUPPORTED_VERBS:
        return True
    if first in lexicon.REFERENCE_PRONOUNS:
        return following in lexicon.AUXILIARIES or following in lexicon.VERB_OPERATIONS
    if first in {"it", "its", "they", "them", "their"}:
        return True
    return first in lexicon.SEQUENCE_MARKERS


def split_clauses(tokens: list[Token]) -> list[tuple[list[Token], bool]]:
    """Split tokens into clauses; the flag marks a sequenced (dependent) clause."""

    clauses: list[tuple[list[Token], bool]] = []
    current: list[Token] = []
    sequenced = False

    def flush(next_sequenced: bool = False) -> None:
        nonlocal current, sequenced
        if _word_tokens(current):
            clauses.append((current, sequenced))
            sequenced = next_sequenced
        current = []

    for index, token in enumerate(tokens):
        lower = token.lower
        if token.kind == "punct" and lower in _CLAUSE_END:
            flush()
            continue
        if token.kind == "punct" and lower == ",":
            if _word_tokens(current) and _starts_clause(tokens[index + 1 :]):
                flush()
            continue
        if lower in _CONNECTORS:
            rest = tokens[index + 1 :]
            if _starts_clause(rest):
                if _word_tokens(current):
                    flush(next_sequenced=lower in _SEQUENCE_WORDS)
                else:
                    # "..., then convert ...": the comma already closed the
                    # previous clause, so carry the sequencing flag forward.
                    sequenced = lower in _SEQUENCE_WORDS
                continue
            if lower in {"and", "or"}:
                current.append(token)
                continue
            continue
        current.append(token)
    flush()
    return clauses


class SemanticParser:
    """Turns one message into a :class:`SemanticFrame`."""

    def __init__(self, index: EntityIndex, facts: FactEngine) -> None:
        self.index = index
        self.facts = facts

    # -- entry point -------------------------------------------------------
    def parse(self, text: str) -> SemanticFrame:
        clauses = split_clauses(tokenize(text))
        requests: list[Request] = []
        previous: int | None = None
        for position, (clause_tokens, sequenced) in enumerate(clauses):
            request = self._parse_clause(clause_tokens, position, sequenced, previous)
            if sequenced and position > 0:
                request = replace(request, dependency=position - 1)
            requests.append(request)
            if request.operation not in {Operation.UNKNOWN, Operation.FRAGMENT}:
                previous = position
        confidence = self._confidence(requests)
        notes = tuple(
            f"unknown term: {term}"
            for request in requests
            for term in request.unknown_terms
        )
        return SemanticFrame(
            text=text,
            requests=tuple(requests),
            confidence=confidence,
            notes=notes,
        )

    # -- one clause --------------------------------------------------------
    def _parse_clause(
        self,
        tokens: list[Token],
        position: int,
        sequenced: bool,
        previous: int | None,
    ) -> Request:
        word_tokens = _word_tokens(tokens)
        lowers = [token.lower for token in word_tokens]
        consumed: set[int] = set()
        clause = join(tokens)

        polarity = (
            Polarity.NEGATIVE
            if any(lower in lexicon.NEGATIONS for lower in lowers)
            else Polarity.POSITIVE
        )
        temporal = self._temporal(lowers)
        output = self._output(lowers, consumed)

        # Fragments ("what about its economy") are recognised before verbs.
        fragment = self._is_fragment(lowers)

        operation = Operation.UNKNOWN
        action_word = ""
        detail = ""

        unsupported = next(
            (index for index, lower in enumerate(lowers) if lower in lexicon.UNSUPPORTED_VERBS),
            None,
        )
        if unsupported is not None:
            operation = Operation.UNSUPPORTED
            action_word = lowers[unsupported]
            detail = lowers[unsupported]
            consumed.add(unsupported)

        if operation is Operation.UNKNOWN and fragment:
            operation = Operation.FRAGMENT

        if operation is Operation.UNKNOWN:
            operation, action_word, detail = self._operation(lowers, consumed)

        # Descriptions ("the country with the largest population") come before
        # kind detection so the kind noun belongs to the reference. Under an
        # explicit list request a plural kind names a set, not one reference.
        if operation is Operation.LIST:
            descriptions: list[Mention] = []
        else:
            descriptions = self._descriptions(word_tokens, lowers, consumed)

        kind, kind_index = self._kind(lowers, consumed)
        metric, direction, superlative_word = self._comparison(lowers, consumed)
        scope, scope_span = self._scope(lowers, consumed)
        requirements = self._requirements(lowers, consumed)
        unit = (
            None
            if operation is Operation.CONVERT
            else self._unit_request(lowers, consumed)
        )

        if metric == "auto" or (metric is None and kind and requirements):
            metric = self._metric_for_kind(kind, metric, requirements)

        subjects, unknown_terms = self._subjects(
            word_tokens, lowers, consumed, descriptions
        )

        if operation is Operation.UNKNOWN:
            operation = self._infer_operation(
                lowers, subjects, kind, requirements, metric, temporal
            )

        # "tell me which has a larger population" is a ranking request even
        # though it opens with a describe verb.
        if (
            operation in {Operation.DESCRIBE, Operation.EXPLAIN}
            and any(word in {"which", "who"} for word in lowers)
            and any(
                word in lexicon.COMPARATIVES or word in lexicon.SUPERLATIVES
                for word in lowers
            )
        ):
            operation = Operation.RANK

        if operation is Operation.CONVERT:
            units, value, convert_target = self._convert_parts(lowers, consumed)
            if convert_target is not None:
                unit = convert_target
        else:
            units, value = None, None

        if operation is Operation.CALCULATE:
            detail = self._expression_text(tokens)

        if operation is Operation.DIAGNOSTICS:
            detail = clause

        if operation is Operation.SEARCH_DOCUMENTS:
            detail = self._remaining_text(lowers, consumed)

        if operation is Operation.RECALL:
            detail = self._remaining_text(lowers, consumed)

        if operation is Operation.SUMMARIZE:
            detail = (
                "conversation"
                if any(lower in lexicon.CONVERSATION_WORDS for lower in lowers)
                else "documents"
            )

        constraints: list[Constraint] = []
        if scope:
            constraints.append(Constraint("scope", scope))
        if superlative_word:
            constraints.append(
                Constraint(
                    "superlative",
                    superlative_word,
                    attribute=metric,
                    direction=direction,
                )
            )

        question_type = self._question_type(lowers, operation)

        return Request(
            clause=clause,
            operation=operation,
            subjects=tuple(subjects),
            requirements=tuple(requirements),
            output=output,
            polarity=polarity,
            question_type=question_type,
            temporal=temporal,
            constraints=tuple(constraints),
            dependency=previous if sequenced else None,
            kind=kind,
            metric=metric,
            direction=direction,
            units=units,
            unit=unit,
            value=value,
            unknown_terms=tuple(unknown_terms),
            detail=detail,
            action_word=action_word,
        )

    # -- detectors ---------------------------------------------------------
    def _is_fragment(self, lowers: list[str]) -> bool:
        if not lowers:
            return False
        if lowers[0] in {"what", "how"} and "about" in lowers[1:3]:
            return True
        first = lowers[0]
        if first in {"and", "also", "plus", "then", "or"} and len(lowers) > 1:
            # "and France?" is an elliptical request, not a new statement.
            return True
        if first in lexicon.REFERENCE_PRONOUNS or first in lexicon.DEMONSTRATIVES:
            return True
        return False

    def _operation(
        self, lowers: list[str], consumed: set[int]
    ) -> tuple[Operation, str, str]:
        for index, lower in enumerate(lowers):
            if lexicon.is_compare_marker(lower):
                consumed.add(index)
                return Operation.COMPARE, lower, ""
        for index, lower in enumerate(lowers):
            operation = lexicon.operation_for(lower)
            if operation is None:
                continue
            if lower == "find" and not any(
                word in lexicon.DOCUMENT_WORDS for word in lowers
            ):
                continue
            consumed.add(index)
            return operation, lower, ""

        # One misspelled action word at the start of the clause still counts.
        for index, lower in enumerate(lowers[:3]):
            if lower in lexicon.NON_ENTITY_WORDS:
                continue
            candidate = lexicon.fuzzy_verb(lower)
            if candidate is None:
                continue
            operation = lexicon.operation_for(candidate)
            if operation is None:
                continue
            consumed.add(index)
            return operation, candidate, ""
        return Operation.UNKNOWN, "", ""

    def _infer_operation(
        self,
        lowers: list[str],
        subjects: list[Mention],
        kind: str | None,
        requirements: list[Requirement],
        metric: str | None,
        temporal: str | None,
    ) -> Operation:
        words = set(lowers)
        superlative = any(word in lexicon.SUPERLATIVES for word in words)
        comparative = any(word in lexicon.COMPARATIVES for word in words)
        if superlative:
            if kind or subjects:
                return Operation.RANK
            return Operation.RANK
        if comparative:
            return Operation.RANK
        if "which" in words or "who" in words:
            if superlative or comparative:
                return Operation.RANK
            return Operation.ATTRIBUTE
        if any(lower in lexicon.SUMMARY_WORDS for lower in lowers):
            return Operation.SUMMARIZE
        named = [
            mention for mention in subjects if mention.kind in {"entity", "description"}
        ]
        if len(named) >= 2:
            return Operation.COMPARE
        if requirements:
            return Operation.ATTRIBUTE
        if subjects:
            if kind or all(
                mention.kind in {"description"} for mention in subjects if mention
            ):
                return Operation.DESCRIBE
            return Operation.DESCRIBE
        if any(word in lexicon.CONVERSATION_WORDS for word in words):
            return Operation.SUMMARIZE
        return Operation.UNKNOWN

    def _descriptions(
        self, word_tokens: list[Token], lowers: list[str], consumed: set[int]
    ) -> list[Mention]:
        mentions: list[Mention] = []
        for index, lower in enumerate(lowers):
            if index in consumed or lower not in lexicon.DETERMINERS:
                continue
            following = index + 1
            if following >= len(lowers) or lowers[following] not in lexicon.KIND_WORDS:
                continue
            if following in consumed:
                continue
            plural = lowers[following].endswith("s")
            if plural and not any(
                word in lexicon.SUPERLATIVES or word in lexicon.COMPARATIVES
                for word in lowers[following + 1 : following + 5]
            ):
                continue
            kind = lexicon.KIND_WORDS[lowers[following]]
            consumed.update({index, following})
            metric = None
            direction = None
            for offset in range(following + 1, min(following + 8, len(lowers))):
                word = lowers[offset]
                if word in lexicon.SUPERLATIVES:
                    metric, direction = lexicon.SUPERLATIVES[word]
                    break
                if word in lexicon.COMPARATIVES:
                    metric, direction = lexicon.COMPARATIVES[word]
                    break
            candidates = tuple(
                entity.name for entity in self.facts.of_kind(kind)
            )
            resolved = None
            if metric is not None:
                key = metric if metric != "auto" else lexicon.KIND_DEFAULT_METRIC.get(kind)
                if key:
                    ranked = self.facts.rank(kind, key, direction=direction or "max")
                    if ranked:
                        resolved = ranked[0].name
                        candidates = ()
            mentions.append(
                Mention(
                    text=f"{lower} {lowers[following]}",
                    kind="description",
                    resolved=resolved,
                    candidates=candidates,
                    detail=kind,
                )
            )
        return mentions

    def _kind(self, lowers: list[str], consumed: set[int]) -> tuple[str | None, int | None]:
        for index, lower in enumerate(lowers):
            if index in consumed:
                continue
            kind = lexicon.kind_for(lower)
            if kind is not None:
                consumed.add(index)
                return kind, index
        return None, None

    def _comparison(
        self, lowers: list[str], consumed: set[int]
    ) -> tuple[str | None, str | None, str | None]:
        for phrase, key, direction in lexicon.PHRASE_METRICS:
            for start in range(0, len(lowers) - len(phrase) + 1):
                if lexicon.phrase_at(_as_tokens(lowers), start, phrase):
                    consumed.update(range(start, start + len(phrase)))
                    return key, direction, " ".join(phrase)
        for index, lower in enumerate(lowers):
            if index in consumed:
                continue
            if lower in lexicon.SUPERLATIVES:
                key, direction = lexicon.SUPERLATIVES[lower]
                consumed.add(index)
                return key, direction, lower
            if lower in lexicon.COMPARATIVES:
                key, direction = lexicon.COMPARATIVES[lower]
                consumed.add(index)
                return key, direction, lower
        return None, None, None

    def _scope(self, lowers: list[str], consumed: set[int]) -> tuple[str | None, tuple[int, int] | None]:
        for index, lower in enumerate(lowers):
            if lower not in lexicon.SCOPE_PREPOSITIONS:
                continue
            start = index + 1
            while start < len(lowers) and lowers[start] in lexicon.DETERMINERS:
                start += 1
            if start >= len(lowers):
                continue
            if (
                lowers[start] in _UNIT_WORDS
                or _YEAR.match(lowers[start])
                or lowers[start] in _DOMAIN_BY_TRIGGER
                or lowers[start] in lexicon.ATTRIBUTE_TRIGGERS
            ):
                continue
            span: list[str] = []
            cursor = start
            while cursor < len(lowers) and cursor - start < 3:
                word = lowers[cursor]
                if word in lexicon.NON_ENTITY_WORDS and word not in {"and"}:
                    break
                if word in lexicon.VERB_OPERATIONS or word in lexicon.COMPARATIVES:
                    break
                span.append(word)
                cursor += 1
            if not span:
                continue
            consumed.update(range(index, cursor))
            return " ".join(span), (index, cursor)
        return None, None

    def _requirements(
        self, lowers: list[str], consumed: set[int]
    ) -> list[Requirement]:
        requirements: list[Requirement] = []
        seen: set[str] = set()

        # Multi-word attribute phrases first.
        for phrase, attribute in lexicon.PHRASE_ATTRIBUTES:
            for start in range(0, len(lowers) - len(phrase) + 1):
                if not lexicon.phrase_at(_as_tokens(lowers), start, phrase):
                    continue
                if any(index in consumed for index in range(start, start + len(phrase))):
                    continue
                consumed.update(range(start, start + len(phrase)))
                self._add_requirement(requirements, seen, attribute, " ".join(phrase))

        for index, lower in enumerate(lowers):
            if index in consumed:
                continue
            base = _singular(lower)
            domain = _DOMAIN_BY_TRIGGER.get(lower) or _DOMAIN_BY_TRIGGER.get(base)
            if domain is not None:
                consumed.add(index)
                attributes = tuple(
                    attribute
                    for attribute in lexicon.DOMAIN_ATTRIBUTES.get(domain, ())
                    if attribute not in seen
                )
                if attributes:
                    seen.update(attributes)
                    requirements.append(
                        Requirement(
                            domain=domain,
                            attributes=attributes,
                            supported=True,
                            trigger=lower,
                        )
                    )
                continue
            attribute = lexicon.ATTRIBUTE_TRIGGERS.get(lower) or lexicon.ATTRIBUTE_TRIGGERS.get(
                base
            )
            if attribute is not None:
                consumed.add(index)
                self._add_requirement(requirements, seen, attribute, lower)
        return requirements

    def _add_requirement(
        self,
        requirements: list[Requirement],
        seen: set[str],
        attribute: str,
        trigger: str,
        domain: str | None = None,
    ) -> None:
        if attribute in seen:
            return
        seen.add(attribute)
        requirements.append(
            Requirement(
                domain=domain or attribute,
                attributes=(attribute,),
                supported=True,
                trigger=trigger,
            )
        )

    def _subjects(
        self,
        word_tokens: list[Token],
        lowers: list[str],
        consumed: set[int],
        descriptions: list[Mention],
    ) -> tuple[list[Mention], list[str]]:
        mentions: list[Mention] = list(descriptions)
        unknown: list[str] = []
        index = 0
        while index < len(lowers):
            if index in consumed:
                index += 1
                continue
            lower = lowers[index]
            if lower in lexicon.REFERENCE_PRONOUNS:
                mentions.append(Mention(text=word_tokens[index].text, kind="pronoun"))
                consumed.add(index)
                index += 1
                continue
            if lower in lexicon.DEMONSTRATIVES:
                # "remember that I like tea" uses `that` as a complementiser, not
                # as a reference; only a demonstrative heading a noun phrase counts.
                following = lowers[index + 1] if index + 1 < len(lowers) else ""
                if following in {
                    "i",
                    "you",
                    "we",
                    "they",
                    "it",
                    "he",
                    "she",
                    "my",
                    "your",
                    "our",
                    "their",
                    "its",
                } or following in lexicon.AUXILIARIES or following in lexicon.VERB_OPERATIONS:
                    index += 1
                    continue
                mentions.append(Mention(text=word_tokens[index].text, kind="demonstrative"))
                consumed.add(index)
                index += 1
                continue
            if len(lower) < 2 or lower in lexicon.NON_ENTITY_WORDS:
                index += 1
                continue
            try:
                term, size = self.index.match(lowers, index)
            except KeyError:
                size = 0
                term = None
            if term is not None and size and all(
                len(lowers[index + offset]) >= 2 for offset in range(size)
            ):
                mentions.append(
                    Mention(
                        text=" ".join(lowers[index : index + size]),
                        kind="entity",
                        resolved=term.key,
                        candidates=(),
                        detail=term.kind,
                    )
                )
                consumed.update(range(index, index + size))
                index += size
                continue
            if len(lower) >= 4:
                fuzzy = self.index.fuzzy(lower)
                if fuzzy is not None:
                    mentions.append(
                        Mention(
                            text=word_tokens[index].text,
                            kind="entity",
                            resolved=fuzzy.key,
                            detail=f"fuzzy:{fuzzy.kind}",
                        )
                    )
                    consumed.add(index)
                    index += 1
                    continue
            raw = word_tokens[index].text
            if (
                raw[:1].isupper()
                and lower not in lexicon.FILLERS
                and len(lower) > 2
                and index > 0
            ):
                unknown.append(raw)
                mentions.append(Mention(text=raw, kind="unknown"))
                consumed.add(index)
            index += 1
        return mentions, unknown

    def _convert_parts(
        self, lowers: list[str], consumed: set[int]
    ) -> tuple[tuple[str, str] | None, float | None, str | None]:
        value: float | None = None
        source: str | None = None
        target: str | None = None
        for index, lower in enumerate(lowers):
            if index in consumed:
                continue
            number = _number(lower)
            if number is not None and value is None:
                value = number
                consumed.add(index)
                if index + 1 < len(lowers) and lowers[index + 1] in _UNIT_WORDS:
                    source = lowers[index + 1]
                    consumed.add(index + 1)
                continue
            if lower in {"to", "in", "into", "as"} and target is None:
                for offset in (1, 2):
                    if index + offset < len(lowers) and lowers[index + offset] in _UNIT_WORDS:
                        target = lowers[index + offset]
                        consumed.update({index, index + offset})
                        break
        if source and target:
            return (source, target), value, None

        # "convert it to feet": only the destination unit is named, so the
        # source unit comes from the previous conversion in the same message.
        if target is not None:
            return None, value, target
        return None, value, None

    def _expression_text(self, tokens: list[Token]) -> str:
        words = [token for token in tokens if token.kind != "punct"]
        skip = {"calculate", "compute", "evaluate", "solve", "what", "is", "the"}
        pieces: list[str] = []
        started = False
        for token in words:
            if token.lower in lexicon.VERB_OPERATIONS and not started:
                started = True
                continue
            if token.lower in skip and not started:
                continue
            pieces.append(token.text)
        return " ".join(pieces) if pieces else join(tokens)

    def _remaining_text(self, lowers: list[str], consumed: set[int]) -> str:
        return " ".join(
            lower for index, lower in enumerate(lowers) if index not in consumed
        )

    def _temporal(self, lowers: list[str]) -> str | None:
        for lower in lowers:
            if lower in lexicon.TEMPORAL_WORDS:
                return lower
            if _YEAR.match(lower):
                return lower
        return None

    def _output(self, lowers: list[str], consumed: set[int]) -> OutputFormat:
        for phrase, output in lexicon.OUTPUT_PHRASES:
            for start in range(0, len(lowers) - len(phrase) + 1):
                if lexicon.phrase_at(_as_tokens(lowers), start, phrase):
                    consumed.update(range(start, start + len(phrase)))
                    return output
        for index, lower in enumerate(lowers):
            if index in consumed:
                continue
            if lower in lexicon.STEP_WORDS:
                consumed.add(index)
                return OutputFormat.STEPS
            if lower in lexicon.SUMMARY_WORDS:
                return OutputFormat.SUMMARY
            if lower == "table":
                consumed.add(index)
                return OutputFormat.TABLE
        return OutputFormat.PROSE

    def _question_type(self, lowers: list[str], operation: Operation) -> QuestionType:
        if operation is Operation.FRAGMENT:
            return QuestionType.FRAGMENT
        if lowers and lowers[0] in lexicon.QUESTION_WORDS:
            return QuestionType.WH
        if any(lower in lexicon.AUXILIARIES for lower in lowers[:3]):
            return QuestionType.YES_NO
        return QuestionType.IMPERATIVE

    def _metric_for_kind(
        self,
        kind: str | None,
        metric: str | None,
        requirements: list[Requirement],
    ) -> str | None:
        """Pick the attribute a comparison should use for this kind."""

        if metric and metric != "auto":
            return metric
        candidates = [
            attribute for requirement in requirements for attribute in requirement.attributes
        ]
        if kind:
            members = self.facts.of_kind(kind)
            for attribute in candidates:
                if any(member.get(attribute) is not None for member in members):
                    return attribute
            return lexicon.KIND_DEFAULT_METRIC.get(kind)
        return candidates[0] if candidates else None

    def _unit_request(
        self, lowers: list[str], consumed: set[int]
    ) -> str | None:
        """Capture an 'in feet' style unit request for attribute answers."""

        for index, lower in enumerate(lowers):
            if index in consumed or lower not in {"in", "as", "to"}:
                continue
            if index + 1 >= len(lowers) or lowers[index + 1] not in _UNIT_WORDS:
                continue
            consumed.update({index, index + 1})
            return lowers[index + 1]
        return None

    def _confidence(self, requests: list[Request]) -> float:
        if not requests:
            return 0.0
        scores: list[float] = []
        for request in requests:
            score = 0.25
            if request.operation not in {Operation.UNKNOWN, Operation.FRAGMENT}:
                score += 0.3
            resolved = sum(1 for mention in request.subjects if mention.resolved)
            score += min(0.3, 0.15 * resolved)
            supported = sum(1 for requirement in request.requirements if requirement.supported)
            score += min(0.2, 0.1 * supported)
            if request.unknown_terms:
                score -= 0.2
            scores.append(max(0.0, min(0.95, score)))
        return round(sum(scores) / len(scores), 3)


def _as_tokens(lowers: list[str]) -> list[Token]:
    """Adapter so phrase helpers can run over plain lowercased words."""

    return [Token(word, word, "word", index) for index, word in enumerate(lowers)]


__all__ = ["SemanticParser", "split_clauses"]
