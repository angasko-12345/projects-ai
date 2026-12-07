# Mathematics: notation, dispatch and operations

The mathematics engine used to have one narrow front door. A request was
stripped of a handful of spoken prefixes with regular expressions, then every
character outside `+ - * / ^ ! = ( ) . ,` was refused. That produced a confusing
failure for perfectly ordinary notation:

```
> evaluate 2x + 1 > 2
I only understand numbers, variables, brackets and the operators + - * / ^ ! = ...
```

SymPy could solve that inequality all along. The defect was in reading the
request, not in doing the mathematics. This layer replaces the reader.

## Three separate jobs

| Module | Job | Never does |
| --- | --- | --- |
| `engines/math_notation.py` | Normalise written maths, tokenise it, check brackets, classify the task and extract its pieces | Evaluate anything: it has no namespace and calls no parser |
| `engines/mathematics.py` | Dispatch a typed request to SymPy and build the answer and steps | Guess what the user meant when classification failed |
| `engines/math_capabilities.py` | State, in one place, which operations are claimed and with what example | Decide how a request is answered |

`MathRequest` is the contract between the first two. It carries the operation,
the expression, the target symbol, substitutions, equations, a limit point,
integration bounds, a value list and a digit count — so the engine receives a
typed task instead of re-parsing prose.

## What is answered

The inventory lives in `engines/math_capabilities.py`; every example there is
executed by `tests/test_math_v2.py`, and every case in
`evaluation/datasets/math_v2.jsonl` runs through the same engine. A capability
that stops working fails both.

| Operation | Example | Notes |
| --- | --- | --- |
| evaluate | `sqrt(2) + 1/3` | Exact rationals, powers, roots, logs, trigonometry, factorials |
| solve | `evaluate 2x + 1 > 2` | Equations, `!=`, and chained comparisons such as `1 < x < 3` |
| solve_system | `solve x + y = 3, x - y = 1` | Comma- or semicolon-separated equations |
| substitute | `evaluate 2x + 1 at x = 3` | `at`, `where`, `given`, `substitute ... into` |
| derivative | `derivative of x^3 + 2x` | Per-term steps, with the rule named |
| integral | `integrate x^2 from 0 to 1` | Indefinite and definite; antiderivative shown |
| limit | `limit of sin(x)/x as x -> 0` | `oo` and `-oo` accepted as points |
| domain / range | `domain of 1/x`, `range of x^2` | Rendered as interval notation |
| simplify / factor / expand | `factor x^2 - 1` | SymPy's exact transformations |
| gcd / lcm / divisors / factorint / isprime / mod | `gcd of 12, 18` | Whole numbers only; a decimal is refused, not rounded |
| mean / median / mode / variance / stdev | `mean of 4, 8, 15, 16, 23, 42` | Exact rationals; variance is the **population** variance |
| determinant / inverse / eigenvalues / transpose / rank | `determinant of [[1, 2], [3, 4]]` | Single matrix, row-major literal |
| compare | `compare 2^10 and 1000` | Exact difference; refuses values it cannot order |
| approximate | `approximate pi to 5 digits` | The only deliberately rounded answer |
| plot | `plot sin(x) from -6 to 6` | Local PNG; one variable at a time |

## Relations are assembled, not parsed whole

`parse_expr` cannot build a chained comparison (`1 < x < 3` raises) and evaluates
`x != 2` to Python's `True`. Both would silently lose the condition, so
`_parse_relations` splits the text on relational operators and constructs
`Lt`/`Le`/`Gt`/`Ge`/`Ne`/`Eq` from the operands. A chain becomes a conjunction;
each conjunct is solved as a set and the sets are intersected.

Answers prefer a one-line reading: `x > 1/2`, `-2 ≤ x ≤ 2`. When no one-liner
exists (`x != 2`) the answer is the set itself, `x ∈ (-∞, 2) ∪ (2, ∞)`.

## Safety model (unchanged in spirit, wider in notation)

* The character whitelist now includes `<>!=|[]{};` — notation, not code.
* Identifier whitelist is still one letter or a known function; `import`,
  `open`, `exec`, `lambda` and friends are refused by name.
* Expressions are still parsed with an empty `__builtins__` namespace.
* The exponent, factorial and operation caps run on the unevaluated syntax tree
  before SymPy computes anything.
* A bare `=` count now ignores `==`, `<=`, `>=` and `!=`, so relations do not
  trip the "one equation at a time" guard.

## Limits and deliberate omissions

* No step-by-step symbolic tutor. Steps name the rule and the pieces R-AGI can
  justify; they do not reconstruct a textbook derivation.
* No systems of inequalities, and no inequality with two unknowns.
* No matrices as expressions inside other operations (`det(A) + 1`).
* No numeric integration fallback: if there is no closed-form antiderivative the
  definite integral is refused rather than approximated.
* No 3D or parametric plotting, and no OCR of handwritten maths.
