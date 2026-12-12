# verytinyllm

A character-level GPT toy built from scratch with PyTorch: a small
decoder-only transformer that learns to predict the next character, then
samples text and lets you prompt it interactively from the terminal.

It loads `input.txt` when present (the included file is a small educational
corpus) and otherwise falls back to a built-in sample. The whole experiment
lives in `tiny_llm.py`; there is no package, dependency file, or test suite.

This is a learning demo, not a maintained product. It duplicates the same
exercise as [`../tinyllm.py`](../tinyllm.py) and overlaps conceptually with
[`../../../small-projects/mini-llm/`](../../../small-projects/mini-llm/), which is the maintained, tested
implementation in this repository.

## Run

```powershell
cd archive/tinyllm-snapshot/verytinyllm
python -m pip install torch
python tiny_llm.py
```

The script trains for 300 CPU-friendly steps, saves the checkpoint to
`tiny_llm.pt` (git-ignored), prints a sample, then enters an interactive
prompt loop (press Enter on an empty line to quit).
