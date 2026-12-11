"""Phase 0 reproducer: adapt_hermes_v4 keeps records it just rejected.

Finding (lane 10 F1 / lane 11 finding 5): ``src/smf_data_v4.py:270-291`` appends
an ``invalid_args`` rejection when a Hermes tool call fails ``validate_call``
but does not ``continue``, so the same record is still assembled and returned
in ``records``.  The module docstring promises the opposite ("fail-closed").

EXPECTED TO FAIL until the product code is fixed: every check asserts the
intended behaviour, not the current one.

Standalone harness script (see tools/run_local_tests.py); no network, no GPU.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import smf_paths as paths  # noqa: E402

paths.configure_local_env()
import smf_data as D  # noqa: E402
import smf_data_v4 as V4  # noqa: E402

FAILS = []
TMP = paths.temp_path("test-regression-v4-hermes-invalid-args")
os.makedirs(TMP, exist_ok=True)


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# A Hermes row whose only tool call is invalid: get_weather requires "city".
tools = json.dumps([{
    "name": "get_weather",
    "description": "Get weather",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}},
                   "required": ["city"]},
}])
row = {
    "id": "synthetic-hermes-invalid-args",
    "tools": tools,
    "conversations": [
        {"from": "human", "value": "What is the weather in Paris?"},
        {"from": "gpt", "value": '<tool_call>{"name": "get_weather", "arguments": {}}</tool_call>'},
        {"from": "tool", "value": '{"temperature": 20}'},
        {"from": "gpt", "value": "It is 20 degrees in Paris."},
    ],
}
path = os.path.join(TMP, "hermes_invalid_args.json")
with open(path, "w", encoding="utf-8") as fh:
    json.dump([row], fh)

records, rejected = V4.adapt_hermes_v4(path, "test-revision", "Apache-2.0", "hermes_func_calling")

check("the invalid call is reported as rejected", any(
    r.get("reason") == "invalid_args" and r.get("row") == row["id"] for r in rejected), rejected)
check("a row rejected for invalid args is not also kept",
      row["id"] not in [r["meta"].get("raw_id") for r in records],
      {"kept": [r["meta"].get("raw_id") for r in records], "rejected": rejected})
check("no kept record contains a tool call that fails validation", all(
    not D.validate_call(D.tools_by_name(r["tools"]), call)
    for r in records
    for m in r["messages"]
    for call in (m.get("tool_calls") or [])),
      [[D.validate_call(D.tools_by_name(r["tools"]), call)
        for m in r["messages"] for call in (m.get("tool_calls") or [])] for r in records])

# A row whose first call is valid but whose later call is invalid must also be
# rejected whole: the rejection must stop assembly at that point, not just skip
# the bad call.
late_row = {
    "id": "synthetic-hermes-late-invalid",
    "tools": tools,
    "conversations": [
        {"from": "human", "value": "What is the weather in Paris?"},
        {"from": "gpt", "value": '<tool_call>{"name": "get_weather", "arguments": {"city": "Paris"}}</tool_call>'},
        {"from": "tool", "value": '{"temperature": 20}'},
        {"from": "gpt", "value": '<tool_call>{"name": "get_weather", "arguments": {}}</tool_call>'},
        {"from": "gpt", "value": "It is 20 degrees in Paris."},
    ],
}
late_path = os.path.join(TMP, "hermes_late_invalid_args.json")
with open(late_path, "w", encoding="utf-8") as fh:
    json.dump([late_row], fh)
late_records, late_rejected = V4.adapt_hermes_v4(late_path, "test-revision", "Apache-2.0", "hermes_func_calling")
check("a later invalid call rejects the whole row",
      late_row["id"] not in [r["meta"].get("raw_id") for r in late_records]
      and any(r.get("reason") == "invalid_args" for r in late_rejected),
      {"kept": [r["meta"].get("raw_id") for r in late_records], "rejected": late_rejected})

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
