"""Offline checks for the proposed SFT v3 transformation.

The v3 canonical record keeps explicit tool calls, preserves ordinary Hermes
final answers after observations, parses the JSON-in-``<tool_call>`` form that
v2 missed, and never trains a tool observation as the final target.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import smf_data as D  # noqa: E402
import smf_data_v3 as V3  # noqa: E402

FAILS = []
TEST_TMP = r"D:\tmp\small-model-fleet\test-sft-v3"
os.makedirs(TEST_TMP, exist_ok=True)


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def tool(name, props=None, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": name,
            "parameters": {
                "type": "object",
                "properties": props or {},
                **({"required": required or []} if required else {}),
            },
        },
    }


def hermes_row(tools, conversations):
    return {"id": "t", "tools": json.dumps(tools), "conversations": conversations}


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    return path


def xlam_row(tools, query, answers):
    return {
        "id": 0,
        "query": query,
        "answers": json.dumps(answers),
        "tools": json.dumps(tools),
    }


def final_of(record):
    return record["messages"][-1]


def final_names(record):
    calls = V3.parse_calls_v3(final_of(record).get("content") or "")
    return [c["name"] for c in calls]


print("== Hermes v3 message categories ==")

# 1. Hermes JSON-in-<tool_call> is parsed and rendered as LFM3 XML.
json_tool_row = hermes_row(
    [tool("do_x", {"q": {"type": "string"}}, ["q"])],
    [
        {"from": "human", "value": "Run do_x."},
        {"from": "gpt", "value": '<tool_call>{"name":"do_x","arguments":{"q":"a"}}</tool_call>'},
    ],
)
path = write_json(os.path.join(TEST_TMP, "temp_hermes_v3_json.json"), [json_tool_row])
recs, stats = V3.normalise_hermes_v3(path)
check("Hermes JSON tool call is parsed", len(recs) == 1 and final_names(recs[0]) == ["do_x"], stats)
check("Hermes JSON tool call is rendered as LFM3 XML", final_of(recs[0]).get("content", "").startswith("<tool_call>\n<function=do_x>"))

# 2. Hermes XML tool call is preserved.
xml_tool_row = hermes_row(
    [tool("do_x", {"q": {"type": "string"}}, ["q"])],
    [
        {"from": "human", "value": "Run do_x."},
        {"from": "gpt", "value": "<tool_call>\n<function=do_x>\n<parameter=q>\na\n</parameter>\n</function>\n</tool_call>"},
    ],
)
path = write_json(os.path.join(TEST_TMP, "temp_hermes_v3_xml.json"), [xml_tool_row])
recs, stats = V3.normalise_hermes_v3(path)
check("Hermes XML tool call is preserved", len(recs) == 1 and final_names(recs[0]) == ["do_x"], stats)

# 3. Hermes ordinary final answer after observation is preserved, not finish.
plain_after_obs_row = hermes_row(
    [tool("do_x", {"q": {"type": "string"}}, ["q"])],
    [
        {"from": "human", "value": "Run do_x and summarize."},
        {"from": "gpt", "value": '<tool_call>{"name":"do_x","arguments":{"q":"a"}}</tool_call>'},
        {"from": "tool", "value": '<tool_response>{"status":"ok"}</tool_response>'},
        {"from": "gpt", "value": "The task is complete. Here is the summary."},
    ],
)
path = write_json(os.path.join(TEST_TMP, "temp_hermes_v3_plain.json"), [plain_after_obs_row])
recs, stats = V3.normalise_hermes_v3(path)
check("Hermes final plain answer is preserved", len(recs) == 1 and final_of(recs[0]).get("content") == "The task is complete. Here is the summary.", stats)
check("Hermes plain final is not finish", "finish" not in final_names(recs[0]), final_names(recs[0]))

# 4. ask_user is preserved as an explicit ask action.
ask_row = hermes_row(
    [tool("ask_user", {"question": {"type": "string"}}, ["question"])],
    [
        {"from": "human", "value": "Open the file."},
        {"from": "gpt", "value": '<tool_call>{"name":"ask_user","arguments":{"question":"Which file?"}}</tool_call>'},
    ],
)
path = write_json(os.path.join(TEST_TMP, "temp_hermes_v3_ask.json"), [ask_row])
recs, stats = V3.normalise_hermes_v3(path)
check("Hermes ask_user is preserved", len(recs) == 1 and final_names(recs[0]) == ["ask_user"], stats)

# 5. Tool observations are never accepted as a final target.
msgs = [
    {"role": "user", "content": "Run do_x."},
    {"role": "assistant", "content": '<tool_call>\n<function=do_x>\n<parameter=q>\na\n</parameter>\n</function>\n</tool_call>'},
    {"role": "tool", "content": '<tool_response>{"status":"ok"}</tool_response>'},
]
check("v3 rejects a tool observation as final target", V3.validate_conversation_v3(msgs) == ["ends_with_tool"], V3.validate_conversation_v3(msgs))
msgs_orphan = [
    {"role": "user", "content": "Run do_x."},
    {"role": "tool", "content": "<tool_response>{}</tool_response>"},
]
check("v3 rejects orphan tool observation", bool(V3.validate_conversation_v3(msgs_orphan)), V3.validate_conversation_v3(msgs_orphan))

# 6. Multi-turn assistant/tool/observation/plain-final is valid.
msgs_ok = msgs + [{"role": "assistant", "content": "Done. Here is the result."}]
check("v3 accepts plain final after observation", V3.validate_conversation_v3(msgs_ok) == [], V3.validate_conversation_v3(msgs_ok))

print("== xLAM v3 message categories ==")
xlam_row_ = xlam_row(
    [tool("do_x", {"q": {"type": "string"}}, ["q"])],
    "Run do_x.",
    [{"name": "do_x", "arguments": {"q": "a"}}],
)
path = write_json(os.path.join(TEST_TMP, "temp_xlam_v3.json"), [xlam_row_])
xlam_recs, stats = D.normalise_xlam(path)
check("xLAM final tool call is preserved", len(xlam_recs) == 1 and final_names(xlam_recs[0]) == ["do_x"], stats)
check("xLAM final target is not plain", not any(k == "plain_text" for k in final_names(xlam_recs[0])), final_names(xlam_recs[0]))

print("== explicit finish/ask actions ==")
# A genuine explicit finish action from the source must remain a finish call.
finish_row = hermes_row(
    [tool("do_x", {"q": {"type": "string"}}, ["q"]), D.FINISH_TOOL],
    [
        {"from": "human", "value": "Do the work."},
        {"from": "gpt", "value": '<tool_call>{"name":"do_x","arguments":{"q":"a"}}</tool_call>'},
        {"from": "tool", "value": '<tool_response>{"status":"ok"}</tool_response>'},
        {"from": "gpt", "value": '<tool_call>{"name":"finish","arguments":{"summary":"done"}}</tool_call>'},
    ],
)
path = write_json(os.path.join(TEST_TMP, "temp_hermes_v3_finish.json"), [finish_row])
recs, stats = V3.normalise_hermes_v3(path)
check("genuine explicit finish action is preserved", len(recs) == 1 and final_names(recs[0]) == ["finish"], stats)

# Malformed/missing required tool arguments must fail safely: no record is emitted.
bad_arg_row = hermes_row(
    [tool("do_x", {"q": {"type": "string"}}, ["q"])],
    [
        {"from": "human", "value": "Do the work."},
        {"from": "gpt", "value": '<tool_call>{"name":"do_x","arguments":{}}</tool_call>'},
    ],
)
path = write_json(os.path.join(TEST_TMP, "temp_hermes_v3_badargs.json"), [bad_arg_row])
recs, stats = V3.normalise_hermes_v3(path)
check("malformed/missing required tool arguments fail safely", recs == [] and stats.get("dropped_invalid_args", 0) == 1, stats)

print("== v3 completion masking ==")
class FakeTokenizer:
    def apply_chat_template(self, msgs, tools=None, tokenize=False, add_generation_prompt=True, **kw):
        return "prompt"
    def __call__(self, text, add_special_tokens=False):
        return {"input_ids": [1, 2, 3]}
    @property
    def eos_token_id(self):
        return 4

rec = xlam_recs[0]
ex, why = V3.to_prompt_completion_v3(rec, FakeTokenizer())
check("v3 prompt/completion render ok", why == "ok", why)
check("v3 completion is assistant target", ex is not None and any(x == 4 for x in ex["labels"]), ex["labels"] if ex else None)
check("v3 prompt is masked", ex is not None and all(x == -100 for x in ex["labels"][:3]), ex["labels"] if ex else None)

print(f"\nFAILURES: {len(FAILS)}")
sys.exit(1 if FAILS else 0)
