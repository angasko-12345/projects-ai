"""Phase 0 reproducer: build_sft_mix_v1 reads fields windowed examples lack.

Finding (lane 10 F10): ``tools/build_sft_mix_v1.py:341-354`` reads
``ex.get("n_prompt_tokens")``, ``ex.get("n_completion_tokens")`` and iterates
``ex.get("messages")`` for tool calls.  ``smf_data_v7.window_record_v7`` emits
``prompt_tokens``, ``completion_tokens``, ``total_tokens``, ``prompt_messages``
and ``target_message`` instead (``smf_data_v7.py:1132-1140``), so
``token_stats`` is ``{"n": 0}`` for every bucket and ``tool_usage_in_windowed``
is all zeros in ``mix_stats.json``/``manifest.json``.

The check is a contract test: a real windowed example is produced at runtime
with the offline fake tokenizer, and the field names read from ``ex`` in the
builder source are extracted with AST (both ``ex.get("k")`` and ``ex["k"]``).

EXPECTED TO FAIL until the product code is fixed: every check asserts the
intended behaviour, not the current one.

Standalone harness script (see tools/run_local_tests.py); no network, no GPU.
"""

import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import smf_paths as paths  # noqa: E402

paths.configure_local_env()
import smf_data as D  # noqa: E402
import smf_data_v5 as V5  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import smf_license as LIC  # noqa: E402

FAILS = []
BUILDER = os.path.join(HERE, "..", "tools", "build_sft_mix_v1.py")


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


class FakeTokenizer:
    """Deterministic character-count tokenizer with the LFM3 chat signature."""

    eos_token_id = 2
    pad_token_id = 0
    vocab_size = 4096

    def __init__(self, chars_per_token=4):
        self.chars_per_token = chars_per_token

    def apply_chat_template(self, messages, tools=None, tokenize=False,
                            add_generation_prompt=False, enable_thinking=None, **kw):
        parts = ["<bos>"]
        if tools is not None:
            parts.append("<tools>" + "|".join(D.tool_name(t) for t in tools) + "</tools>")
        for m in messages:
            parts.append(f"<|{m.get('role')}|>{m.get('content') or ''}</|{m.get('role')}|>")
            for c in m.get("tool_calls") or []:
                parts.append(D.render_tool_calls([c]))
        if add_generation_prompt:
            parts.append("<|assistant|>")
        return "".join(parts)

    def __call__(self, text, add_special_tokens=False):
        n = max(1, (len(text or "") + self.chars_per_token - 1) // self.chars_per_token)
        return {"input_ids": list(range(n))}


def fixture_record():
    decision = LIC.fixture_decision(V7.OPENHANDS_DS, "rev-oh", declared_license="cc-by-4.0")
    decision["dataset_id"] = V7.OPENHANDS_DS
    decision["fixture"] = True
    messages = [
        {"role": "user", "content": "List /workspace."},
        {"role": "assistant",
         "content": D.render_tool_calls([{"name": "fs_list", "arguments": {"path": "/workspace"}}]),
         "tool_calls": [{"name": "fs_list", "arguments": {"path": "/workspace"}}]},
        {"role": "tool", "content": "a.py\nb.py"},
        {"role": "assistant", "content": "Done."},
    ]
    meta = {"group_id": "g1", "source_line": 1, "adapter_version": V7.ADAPTER_VERSION}
    return V5._new_record(V7.OPENHANDS_DS, "rev-oh", decision, messages, "r1", "fixture_v7", meta)


examples, rejected = V7.window_record_v7(fixture_record(), FakeTokenizer(),
                                         max_prompt=2048, max_completion=512, max_total=2560,
                                         finish_policy="native_sft")
check("a real windowed example is produced", len(examples) >= 1, rejected)
example = examples[0] if examples else {}

# Field names the builder reads from a windowed example.
tree = ast.parse(open(BUILDER, encoding="utf-8").read())
read_keys = set()
for node in ast.walk(tree):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
        if isinstance(node.func.value, ast.Name) and node.func.value.id == "ex":
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                read_keys.add(node.args[0].value)
    elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "ex":
        if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            read_keys.add(node.slice.value)

check("builder reads at least one field from ex (sanity)", len(read_keys) > 0, read_keys)
missing = sorted(read_keys - set(example))
check("every field build_sft_mix_v1 reads exists on a windowed example",
      not missing, {"read": sorted(read_keys), "missing": missing,
                    "example_has": sorted(example)})

# The consequence: token stats are only populated from the fields the example
# really emits (prompt_tokens/completion_tokens), not from invented n_* names.
prompt_lengths = [example.get("prompt_tokens") for _ in [0]
                  if isinstance(example.get("prompt_tokens"), int)]
completion_lengths = [example.get("completion_tokens") for _ in [0]
                      if isinstance(example.get("completion_tokens"), int)]
check("prompt token lengths are collected from a real example", bool(prompt_lengths),
      {"prompt_tokens": example.get("prompt_tokens")})
check("completion token lengths are collected from a real example", bool(completion_lengths),
      {"completion_tokens": example.get("completion_tokens")})

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
