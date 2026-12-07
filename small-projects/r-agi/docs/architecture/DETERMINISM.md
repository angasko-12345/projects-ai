# Determinism in R-AGI

R-AGI's first design principle is determinism: *given identical input,
conversation state, configuration and knowledge state, it produces equivalent
results*. This note records where that promise is enforced, where it is
deliberately relaxed, and how it is measured.

## 1. What is guaranteed

| Surface | Guarantee | Enforced by |
| --- | --- | --- |
| Intent classification | Same text → same intent, same matched rule | ordered rules, no randomness (`core/intent.py`) |
| Semantic parsing | Same text + same vocabulary → identical `SemanticFrame` | `SemanticParser`, deterministic token order (`core/semantics/parser.py`) |
| Entity resolution | Same names → same entity | longest-match over a sorted index (`core/semantics/resolve.py`) |
| Knowledge retrieval | Same query → same top hit and same alternatives | scoring + explicit tie-break on entry key (`engines/knowledge.py`) |
| Structured facts | Same question → same formatting | table lookups, formatted by attribute (`engines/facts.py`) |
| Mathematics | Same expression → same symbolic answer | SymPy with fixed options (`engines/mathematics.py`) |
| Composed replies | Same outcomes → identical markdown | `ResponseComposer` (`core/semantics/compose.py`) |
| Tone phrases | Same seed + same level + same call order → same lines | seeded `random.Random` (`core/personality.py`) |
| Jokes / riddles | Same seed + same history → same pick | seeded `random.Random` (`engines/conversation.py`) |
| "A random fact" | Same seed → same entry | seeded `random.Random` (`engines/knowledge.py`) |
| Turn routing | Same text + state → same route, same reply | ordered `Route` tuple, first match wins (`core/router.py`) |

## 2. The one seed

`core.personality.DEFAULT_SEED` (0) is the single deterministic seed used for
phrase and content selection. `ConversationEngine` and `KnowledgeEngine` take the
same value. Before the 2.0 work these three used `random.Random(None)`, i.e.
system entropy, so two runs of the same conversation produced different jokes,
greetings and random facts. The determinism suite in
`evaluation/datasets/determinism.jsonl` caught it (identical output on 9 of 12
replays); after the fix it is 12 of 12.

The seed changes *which* static phrasing appears, never the content: no fact, no
calculation and no refusal depends on it.

## 3. What is intentionally not deterministic

| Behaviour | Why | How it stays honest |
| --- | --- | --- |
| Clock and date answers | They answer a question about *now* | excluded from determinism checks; formatting is stable |
| Conversation ids, plot filenames | Fresh identifiers each session | never shown as content |
| Performance timings | Machine-dependent | measured only by `python -m evaluation.benchmark`, never asserted in `tests/` |
| User-written memory and knowledge | User data, not engine output | snapshot included in a report fingerprint |

Restarting the application resets in-memory context (follow-up subjects, riddle
state). That is persistence, not nondeterminism: the same restart always yields
the same behaviour.

## 4. How it is measured

`evaluation/datasets/determinism.jsonl` holds twelve multi-turn inputs. The
runner asks each one of two independent `Brain` instances (separate temporary
databases) and requires identical reply text per turn:

```bash
python -m evaluation.runner --suite determinism --check
```

The gate is `identical == 1.0`. Any new source of nondeterminism in a reply fails
the gate before it reaches a user.

### 4.1 Refactor parity

`evaluation/datasets/parity.jsonl` replays 135 cases / 177 turns through a fresh
`Brain` per case and compares six reply fields - text, kind, action, `persist`,
whether an image was produced, and metadata - against
`evaluation/baselines/parity.json`. The golden file was captured from the P0
implementation *before* P1 moved dispatch into `core/router.py`; `timings` is the
only metadata key excluded, because P1 adds it on purpose.

```bash
python -m evaluation.runner --suite parity --check
```

The gate is `identical == 1.0` over at least 120 utterances. Regenerating the
golden file to make a failing case pass defeats the gate: it is a record of what
the old code did, not a target to move.

## 5. Adding behaviour without breaking it

1. Iterate over sorted collections, never over sets, when order affects output.
2. Do not read the clock inside an answer that is not *about* the clock.
3. If a selection needs variety, take a `random.Random` seeded from
   `DEFAULT_SEED` and draw from a sorted pool.
4. Add a case to the determinism dataset when a new reply path appears.
