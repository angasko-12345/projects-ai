# Evaluation baselines

`p4.json` is a recorded historical baseline, not a claim that every gate was met.

Known gap: `parity.identical` is recorded as `0.977778` while its gate is
`min: 1.0`. This is a known pre-existing baseline gap, and the gate still
applies to new runs. Do not regenerate or edit the baseline to make it pass.

`logic.contradictions` is a lower-is-better metric (0 is good) and is now
registered in `LOWER_IS_BETTER` in `evaluation/runner.py`, so an increase
against the baseline is reported as a regression.
