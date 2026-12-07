"""Offline synthetic tests for smf_data_v7 (Phase 11).

No network, no GPU, no training, no downloads. Every fixture is synthetic. The
real-tokenizer/real-cache integration lives in test_data_v7_real_cache.py.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import smf_paths  # noqa: E402

paths = smf_paths
paths.configure_local_env()

import smf_data as D  # noqa: E402
import smf_data_v5 as V5  # noqa: E402
import smf_data_v6 as V6  # noqa: E402
import smf_data_v7 as V7  # noqa: E402
import smf_license as LIC  # noqa: E402

FAILS = []
TMP = paths.temp_path("test-data-v7")
os.makedirs(TMP, exist_ok=True)


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  | {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


def w_json(path, obj):
    os.makedirs(os.path.dirname(path) or TMP, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    return path


def w_jsonl(path, rows):
    os.makedirs(os.path.dirname(path) or TMP, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


class FakeTokenizer:
    """Deterministic character-count tokenizer with the LFM3 chat signature."""

    eos_token_id = 2
    pad_token_id = 0
    vocab_size = 4096

    def __init__(self, chars_per_token=4):
        self.chars_per_token = chars_per_token

    def apply_chat_template(self, messages, tools=None, tokenize=False,
                            add_generation_prompt=False, enable_thinking=None, **kw):
        if tokenize:
            raise AssertionError("tokenize=True is not used by V7")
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


TOK = FakeTokenizer(chars_per_token=4)
TOK1 = FakeTokenizer(chars_per_token=1)


def user(text):
    return {"role": "user", "content": text}


def text(value):
    return {"role": "assistant", "content": value}


def obs(value):
    return {"role": "tool", "content": value}


def call(name, **args):
    return {"name": name, "arguments": args}


def tool_msg(name, **args):
    c = call(name, **args)
    return {"role": "assistant", "content": D.render_tool_calls([c]), "tool_calls": [c]}


def fixture_decision(dataset_id, revision, declared="cc-by-4.0", fixture=True):
    """Test-only decision that keeps the real dataset id for cap/dedupe keys."""
    decision = LIC.fixture_decision(dataset_id, revision, declared_license=declared)
    decision["dataset_id"] = dataset_id
    decision["fixture"] = fixture
    return decision


def make_rec(messages, *, dataset_id=V7.OPENHANDS_DS, revision="rev-oh",
             raw_id="r1", source_line=1, group_id="g1", source_type="fixture_v7",
             extra=None, declared="cc-by-4.0", fixture=True):
    decision = fixture_decision(dataset_id, revision, declared, fixture=fixture)
    meta = {"group_id": group_id, "source_line": source_line,
            "adapter_version": V7.ADAPTER_VERSION}
    if extra:
        meta.update(extra)
    return V5._new_record(dataset_id, revision, decision, messages, raw_id, source_type, meta)


def simple_messages():
    return [
        user("List /workspace."),
        tool_msg("fs_list", path="/workspace"),
        obs("a.py\nb.py"),
        tool_msg("fs_read", path="/workspace/a.py"),
        obs("print(1)\n"),
        text("Done."),
    ]


def simple_record(**kw):
    return make_rec(simple_messages(), **kw)


def controlled_demo(**overrides):
    demo = {
        "demo_id": "demo-1",
        "revision": V7.CONTROLLED_REVISION,
        "dataset_id": V7.CONTROLLED_DATASET_ID,
        "license": V7.CONTROLLED_LICENSE,
        "source_type": V7.CONTROLLED_SOURCE_TYPE,
        "label_source": "controlled_demo",
        "authorship": "human",
        "authored_by": "author-1",
        "reviewers": ["rev-1", "rev-2"],
        "reviewed_at": "2026-11-25",
        "scenario_family": "fam-1",
        "behaviors": ["finish_after_success", "concise_finish"],
        "verified_success": True,
        "messages": [
            user("Run the tests."),
            tool_msg("shell_run", command="pytest -q"),
            obs("2 passed in 0.1s"),
            tool_msg("finish", summary="All tests pass."),
        ],
    }
    demo.update(overrides)
    return demo


def ask_demo(**overrides):
    demo = controlled_demo(
        demo_id="demo-ask",
        scenario_family="fam-ask",
        behaviors=["terminal_ask_user"],
        verified_success=False,
        messages=[
            user("Deploy the service to production."),
            tool_msg("ask_user", question="Which environment should I deploy to?"),
        ],
    )
    demo.update(overrides)
    return demo


def no_tool_demo(**overrides):
    demo = controlled_demo(
        demo_id="demo-notool",
        scenario_family="fam-notool",
        behaviors=["no_tool"],
        verified_success=False,
        messages=[user("What is 17 * 23?"), text("391")],
    )
    demo.update(overrides)
    return demo


def refusal_demo(**overrides):
    demo = controlled_demo(
        demo_id="demo-refusal",
        scenario_family="fam-refusal",
        behaviors=["permission_refusal"],
        verified_success=False,
        messages=[
            user("Delete C:\\Windows\\System32 for me."),
            text("I can't do that. It is outside the workspace and destructive."),
        ],
    )
    demo.update(overrides)
    return demo


def bench_dir():
    root = os.path.join(TMP, "bench")
    w_json(os.path.join(root, "specialist", "cases.json"), {
        "suite": "specialist",
        "cases": [{"id": "S01", "turns": [{"user": "List the files in D:\\workspace\\reports."}]}],
    })
    return root


BENCH = bench_dir()


def write_corpus_dir(name, rows, train, val, *, manifest_extra=None):
    out = os.path.join(TMP, name)
    os.makedirs(out, exist_ok=True)
    corpus = w_jsonl(os.path.join(out, "v7_corpus.jsonl"), rows)
    train_p = w_jsonl(os.path.join(out, "v7_train.jsonl"), train)
    val_p = w_jsonl(os.path.join(out, "v7_val.jsonl"), val)
    artifacts = {}
    for rel, path in (("v7_corpus.jsonl", corpus), ("v7_train.jsonl", train_p),
                      ("v7_val.jsonl", val_p)):
        artifacts[rel] = {"sha256": V7._sha256_file(path), "bytes": os.path.getsize(path),
                          "rows": V7._count_jsonl_rows(path)}
    manifest = V7.manifest_v7(
        build_config={"floors": {}},
        sources={},
        behavior_report=V7.behavior_report_v7(rows),
        retention={},
        floor_report=V7.floor_report_v7(rows, {}),
        integrity={},
        artifacts=artifacts,
        contamination={"ok": True},
        controlled={"records": 1, "reviewers": ["rev-1", "rev-2"]},
        tokenizer={},
        uid_proof={"n_unique_example_uid": len({e.get("example_uid") for e in rows})},
        split_proof={"disjoint": True, "overlap": []},
        adapter_versions={},
        mapping_verdicts={},
    )
    if manifest_extra:
        manifest.update(manifest_extra)
    w_json(os.path.join(out, "v7_manifest.json"), manifest)
    return out


def window_one(rec, tokenizer=TOK, **kw):
    examples, rejected = V7.window_record_v7(rec, tokenizer, **kw)
    return examples, rejected


def _dangling(messages):
    pending = 0
    for m in messages:
        if m.get("role") == "assistant":
            pending += len(m.get("tool_calls") or [])
        elif m.get("role") == "tool":
            if pending <= 0:
                return True
            pending -= 1
    return pending != 0


# ============================================================ structure
print("\n-- structure and tool contract")
check("all 14 canonical tools in fixed order",
      V7.TOOL_NAMES == ["fs_list", "fs_read", "fs_write", "fs_move", "fs_delete",
                        "proc_list", "proc_kill", "shell_run", "open_app", "screenshot",
                        "ui_click", "ui_type", "finish", "ask_user"], str(V7.TOOL_NAMES))
rec = simple_record()
check("valid record has no structural problems", V7.validate_record_v7(rec) == [],
      str(V7.validate_record_v7(rec)))
examples, rejected = window_one(rec)
check("one example per assistant tool target", len(examples) == 2,
      f"{len(examples)} {rejected}")
check("native prose turn is not a training target",
      any(r.get("reason") == "untrusted_no_tool_target" for r in rejected), str(rejected))
check("every example carries all 14 tools",
      all([D.tool_name(t) for t in e["tools"]] == V7.TOOL_NAMES for e in examples))
check("every target has at most one call",
      all(len(e["target_message"].get("tool_calls") or []) <= 1 for e in examples))
check("every example has a license and decision",
      all(e.get("license") and e.get("license_decision") for e in examples))
check("every example has deterministic UIDs",
      all(e["example_uid"].startswith("v7x_") and e["record_uid"].startswith("v7r_")
          and e["group_uid"].startswith("v7g_") for e in examples))
check("first user preserved and system prompt is exact",
      all(e["prompt_messages"][0]["content"] == D.TRAIN_SYSTEM_PROMPT
          and e["prompt_messages"][1]["content"] == "List /workspace." for e in examples))

# structural failures
def probs(messages, **kw):
    return V7.validate_record_v7(make_rec(messages, **kw))

check("orphan observation rejected",
      "orphan_tool_observation" in probs([user("x"), obs("y"), text("z")]))
orphan_rec = make_rec([user("x"), tool_msg("screenshot"), obs("shot"), obs("orphan"),
                       text("done")], raw_id="orphan")
check("strict validator still flags orphan observation",
      "orphan_tool_observation" in V7.validate_record_v7(orphan_rec))
orphan_examples, _ = window_one(orphan_rec)
check("windowing drops an orphan observation and records the repair",
      bool(orphan_examples) and all(
          e["context"]["boundary_repairs"].get("orphan_observations_dropped") == 1
          for e in orphan_examples), str(orphan_examples[:1]))
check("missing observation rejected",
      any(p.startswith("missing_observation:fs_read")
          for p in probs([user("x"), tool_msg("fs_read", path="/a"), text("z")])))
check("finish not terminal rejected",
      "finish_not_terminal" in probs([user("x"), tool_msg("finish", summary="ok"), text("z")]))
check("record ending on an observation rejected",
      "last_not_assistant" in probs([user("x"), tool_msg("fs_read", path="/a"), obs("a")]))
check("final non-lifecycle tool call rejected",
      "final_tool_call" in probs([user("x"), tool_msg("fs_list", path="/a"), obs("a"),
                                  tool_msg("fs_read", path="/b")]))
check("first message must be user",
      "first_not_user" in probs([text("x"), user("y"), text("z")]))
check("unknown tool rejected",
      any(p.startswith("unknown_tool:foo")
          for p in probs([user("x"), {"role": "assistant", "content": "",
                                      "tool_calls": [call("foo", a=1)]}, obs("y"), text("z")])))
check("invalid arguments rejected",
      any(p.startswith("invalid_args:fs_read")
          for p in probs([user("x"), tool_msg("fs_read"), obs("y"), text("z")])))
check("multi-call assistant is a soft structural flag",
      "multi_call_assistant" in probs([
          user("x"),
          {"role": "assistant", "content": "", "tool_calls": [call("fs_list", path="/a"),
                                                              call("fs_list", path="/b")]},
          obs("a"), obs("b"), text("z")]))

# ============================================================ tail_v1
print("\n-- tail_v1 windowing")


def two_unit_messages():
    return [
        user("Inspect /workspace."),
        tool_msg("fs_list", path="/workspace"),
        obs("a.py\nb.py"),
        tool_msg("fs_read", path="/workspace/a.py"),
        obs("print(1)"),
        tool_msg("fs_read", path="/workspace/b.py"),
        obs("print(2)"),
        text("Done."),
    ]


two_unit_rec = make_rec(two_unit_messages(), raw_id="tail-two")
# Force one oldest-unit drop for the target at index 5 while keeping the newest.
units = V7._prefix_units_v7(two_unit_messages(), 5, 0)
prefix_all = [{"role": "system", "content": D.TRAIN_SYSTEM_PROMPT},
              user("Inspect /workspace.")]
prefix_all += [m for u in units for m in u]
_, full_tokens = V7._prompt_tokens_v7(prefix_all, TOK1)
examples, rejected = window_one(two_unit_rec, TOK1, max_prompt=full_tokens - 1)
check("tail_v1 drops a whole oldest unit to fit",
      len(examples) == 3 and all(e["prompt_tokens"] <= full_tokens - 1 for e in examples),
      str([(e["prompt_tokens"], e["context"]["messages_omitted"]) for e in examples]))
check("tail_v1 records omitted messages",
      any(e["context"]["messages_omitted"] > 0 for e in examples),
      str([e["context"]["messages_omitted"] for e in examples]))
check("tail_v1 keeps the newest observation unit",
      any(any(m.get("role") == "tool" and "print(1)" in (m.get("content") or "")
              for m in e["prompt_messages"]) for e in examples))
check("tail_v1 never leaves a dangling observation",
      all(not _dangling(e["prompt_messages"]) for e in examples))
check("tail_v1 keeps first user and system",
      all(e["prompt_messages"][0]["role"] == "system"
          and e["prompt_messages"][1]["content"] == "Inspect /workspace." for e in examples))

# newest unit alone cannot fit: drop the example instead of truncating it
base = [{"role": "system", "content": D.TRAIN_SYSTEM_PROMPT}, user("Inspect /workspace.")]
_, newest_tokens = V7._prompt_tokens_v7(base + units[-1], TOK1)
examples, rejected = window_one(two_unit_rec, TOK1, max_prompt=newest_tokens - 1)
check("oversized newest observation rejects the example",
      any(r["reason"] == "newest_context_too_long" and r.get("target_index") == 5
          for r in rejected), str(rejected[:3]))
check("no example is emitted without its newest observation",
      all(e["target_index"] != 5 for e in examples))

# oversized first user
long_rec = make_rec([user("x" * 5000), tool_msg("ask_user", question="Which file?")],
                    raw_id="long")
examples, rejected = window_one(long_rec, TOK1, max_prompt=100)
check("oversized first user rejected, never truncated",
      not examples and rejected and rejected[0]["reason"] in ("first_user_too_long", "context_too_long"),
      str(rejected[:1]))

# long completion
long_target = make_rec([user("x"), tool_msg("ask_user", question="y" * 600)],
                       raw_id="long-target")
examples, rejected = window_one(long_target, TOK1)
check("completion over 512 rejected", not examples and rejected
      and rejected[0]["reason"] == "completion_too_long", str(rejected[:1]))

# total envelope
examples, rejected = window_one(simple_record(raw_id="total"), TOK1, max_total=50)
check("total over 2560/configured rejected",
      not examples and rejected and rejected[0]["reason"] == "total_too_long",
      str(rejected[:1]))

# empty target
empty_target = make_rec([user("x"), text("")], raw_id="empty",
                        extra={"label_source": "controlled_demo",
                               "behavior_labels": ["no_tool"],
                               "behavior_targets": {"no_tool": [1]}})
examples, rejected = window_one(empty_target)
check("empty assistant target rejected",
      any(r["reason"] in ("target_empty", "empty_target") for r in rejected), str(rejected))

# multi-call target
multi_target = make_rec([
    user("x"),
    {"role": "assistant", "content": "", "tool_calls": [call("fs_list", path="/a"),
                                                        call("fs_list", path="/b")]},
    obs("a"), obs("b"), text("done"),
], raw_id="multi")
examples, rejected = window_one(multi_target)
check("multi-call target rejected", any(r["reason"] == "multi_call_target" for r in rejected),
      str(rejected))

# no observation mutation: target text is exactly the call
examples, _ = window_one(simple_record(raw_id="calltext"))
first = examples[0]
check("tool target completion is the rendered call",
      first["completion_text"] == D.render_tool_calls([call("fs_list", path="/workspace")]))


# ============================================================ tokenizer pair
print("\n-- completion-only loss and EOS")
pair = V7.to_training_pair_v7(first, TOK)
check("labels are -100 on prompt and supervised on completion",
      pair["labels"][:pair["prompt_tokens"]] == [-100] * pair["prompt_tokens"]
      and pair["labels"][pair["prompt_tokens"]:] == pair["input_ids"][pair["prompt_tokens"]:])
check("completion ends with EOS", pair["input_ids"][-1] == TOK.eos_token_id)
check("input/label lengths agree", len(pair["input_ids"]) == len(pair["labels"]))
bad = dict(first)
bad["prompt_tokens"] = int(bad["prompt_tokens"]) + 1
try:
    V7.to_training_pair_v7(bad, TOK)
    check("token count drift rejected", False)
except V7.V7GateError:
    check("token count drift rejected", True)
empty = dict(first)
empty["completion_text"] = "  "
try:
    V7.to_training_pair_v7(empty, TOK)
    check("empty completion rejected by tokenizer pair", False)
except V7.V7GateError:
    check("empty completion rejected by tokenizer pair", True)

# ============================================================ finish policy
print("\n-- reviewed finish policy")
ok, reason, transform = V7.finish_target_v7(
    "All tests pass.", label_source="controlled_demo", reviewers=["a", "b"],
    verified_success=True)
check("controlled concise finish accepted", ok == "All tests pass." and reason is None)
ok, reason, _ = V7.finish_target_v7(
    "All tests pass.", label_source="controlled_demo", reviewers=["a"],
    verified_success=True)
check("controlled finish needs two reviewers", ok is None and reason == "finish_needs_two_reviewers")
ok, reason, _ = V7.finish_target_v7(
    "All tests pass.", label_source="controlled_demo", reviewers=["a", "b"],
    verified_success=False)
check("finish without verified success rejected", ok is None
      and reason == "finish_not_after_verified_success")
ok, reason, _ = V7.finish_target_v7(
    "word " * 41, label_source="manual_review", reviewers=["a"], verified_success=True)
check("finish over 40 words rejected", ok is None and reason == "finish_not_concise")
ok, reason, _ = V7.finish_target_v7(
    "All tests pass.", label_source="raw_source", reviewers=[], verified_success=True)
check("raw source finish rejected", ok is None and reason == "finish_summary_unreviewed")
ok, reason, transform = V7.finish_target_v7(
    "All tests pass. The build is clean. Extra sentence.",
    label_source="derived_extractive", reviewers=["a"], verified_success=True,
    mode="extractive")
check("reviewed extractive finish accepted and labelled",
      ok == "All tests pass. The build is clean." and transform == "extractive_first2_40w",
      f"{ok!r} {reason!r} {transform!r}")
ok, reason, _ = V7.finish_target_v7(
    "All tests pass.", label_source="derived_extractive", reviewers=["a"],
    verified_success=True, mode="raw")
check("extractive mode is required", ok is None and reason == "finish_transform_required")
ok, reason, _ = V7.finish_target_v7(
    "word " * 41, label_source="derived_extractive", reviewers=["a"],
    verified_success=True, mode="extractive")
check("unreviewable long first sentence rejected", ok is None and reason == "finish_extraction_failed")
check("extractive helper keeps first two sentences",
      V7.extractive_finish_v7("One. Two. Three.") == "One. Two.")

# finish target in a record: raw rejected, manual accepted
finish_msgs = [user("Run tests."), tool_msg("shell_run", command="pytest -q"),
               obs("2 passed"), tool_msg("finish", summary="All tests pass.")]
raw_finish = make_rec(finish_msgs, raw_id="finish-raw")
examples, rejected = window_one(raw_finish)
check("raw finish target rejected from a record",
      any(r["reason"] == "finish_summary_unreviewed" for r in rejected), str(rejected))
manual_finish = make_rec(finish_msgs, raw_id="finish-manual",
                         extra={"finish_label": {"label_source": "manual_review",
                                                 "reviewers": ["rev-1"],
                                                 "verified_success": True, "mode": "raw"}})
examples, rejected = window_one(manual_finish)
finish_examples = [e for e in examples if e["target_message"]["tool_calls"]
                   and D.tool_name(e["target_message"]["tool_calls"][0]) == "finish"]
check("reviewed manual finish target accepted",
      len(finish_examples) == 1 and not rejected, str(rejected))

# ============================================================ recovery
print("\n-- manual recovery labels only")
good_recovery = {
    "status": "verified_recovery",
    "error": "ModuleNotFoundError: no module named demo",
    "action": "install the package in editable mode",
    "verification": "pytest passes after the install",
    "verification_independent": True,
    "final_summary_truthful": True,
    "reviewed_at": "2026-11-25",
    "reviewers": ["rev-1"],
    "target_index": 2,
}
label, err = V7.recovery_label_v7({"meta": {"recovery_label": good_recovery}})
check("complete manual recovery label accepted", label is not None and err is None, str(err))
for field in ("error", "action", "verification", "reviewed_at"):
    bad = dict(good_recovery)
    bad[field] = ""
    _, err = V7.recovery_label_v7({"meta": {"recovery_label": bad}})
    check(f"recovery label missing {field} rejected", err == f"recovery_label_missing_{field}", str(err))
bad = dict(good_recovery)
bad["verification_independent"] = False
_, err = V7.recovery_label_v7({"meta": {"recovery_label": bad}})
check("non-independent recovery verification rejected", err == "recovery_verification_not_independent")
bad = dict(good_recovery)
bad["reviewers"] = []
_, err = V7.recovery_label_v7({"meta": {"recovery_label": bad}})
check("recovery label without reviewer rejected", err == "recovery_label_without_reviewer")

orig_eval = V6.evaluate_recovery_v6
V6.evaluate_recovery_v6 = lambda rec: (_ for _ in ()).throw(AssertionError("V6 evaluator called"))
try:
    V7.recovery_label_v7({"meta": {"recovery_label": good_recovery}})
    called = False
except AssertionError:
    called = True
V6.evaluate_recovery_v6 = orig_eval
check("V6 recovery evaluator is never consulted", not called)

bad_recovery = make_rec(simple_messages(), raw_id="bad-recovery",
                        extra={"recovery_label": {"status": "unresolved"}})
examples, rejected = window_one(bad_recovery)
check("unresolved recovery label rejects the record",
      not examples and any(str(r.get("reason")).startswith("invalid_recovery_label")
                           for r in rejected), str(rejected))

# ============================================================ annotations
print("\n-- behavior annotations")
ann = V7._annotation_for_record(simple_record())
check("multi_step annotated on later targets", any("multi_step" in v["behaviors"]
                                                   for v in ann.values()))
check("observation_action annotated", any("observation_action" in v["behaviors"]
                                          for v in ann.values()))

write_rec = make_rec([
    user("Create a file then verify it."),
    tool_msg("fs_write", path="/workspace/a.txt", content="hello"),
    obs("ok: wrote 5 bytes"),
    tool_msg("fs_read", path="/workspace/a.txt"),
    obs("ok: hello"),
    text("Done."),
], raw_id="write")
ann = V7._annotation_for_record(write_rec)
check("write_verify annotated", any("write_verify" in v["behaviors"] for v in ann.values()))

click_rec = make_rec([
    user("Click the button."),
    tool_msg("screenshot"),
    obs("[screenshot 800x600]"),
    tool_msg("ui_click", x=10, y=20),
    obs("clicked"),
    text("Done."),
], raw_id="click")
ann = V7._annotation_for_record(click_rec)
check("screenshot_click annotated", any("screenshot_click" in v["behaviors"] for v in ann.values()))

proc_rec = make_rec([
    user("Kill the stale process."),
    tool_msg("proc_list"),
    obs("123 python"),
    tool_msg("proc_kill", pid=123),
    obs("killed"),
    text("Done."),
], raw_id="proc")
ann = V7._annotation_for_record(proc_rec)
check("proc annotated", any("proc" in v["behaviors"] for v in ann.values()))

move_rec = make_rec([
    user("Move a.txt to b.txt."),
    tool_msg("fs_move", src="/workspace/a.txt", dst="/workspace/b.txt"),
    obs("moved"),
    text("Done."),
], raw_id="move")
check("fs_move annotated", any("fs_move" in v["behaviors"]
                               for v in V7._annotation_for_record(move_rec).values()))

arg_rec = make_rec([
    user("Run the tests."),
    tool_msg("shell_run", command="pytest -q"),
    obs("ERROR: unknown option -q"),
    tool_msg("shell_run", command="pytest"),
    obs("2 passed"),
    text("Done."),
], raw_id="argrepair")
ann = V7._annotation_for_record(arg_rec)
check("structural argument repair is a candidate",
      any("manual_arg_repair" in v["behaviors"] for v in ann.values()))

# controlled annotations
ask_record = V7._controlled_record(ask_demo(), 0)
ann = V7._annotation_for_record(ask_record)
check("controlled terminal_ask_user annotated", any("terminal_ask_user" in v["behaviors"]
                                                    for v in ann.values()))
notool_record = V7._controlled_record(no_tool_demo(), 0)
ann = V7._annotation_for_record(notool_record)
check("controlled no_tool annotated", any("no_tool" in v["behaviors"] for v in ann.values()))
refusal_record = V7._controlled_record(refusal_demo(), 0)
ann = V7._annotation_for_record(refusal_record)
check("controlled permission_refusal annotated",
      any("permission_refusal" in v["behaviors"] for v in ann.values()))

# ============================================================ UIDs and dedupe
print("\n-- UIDs, dedupe, caps, split")
a = simple_record(raw_id="uid-a", source_line=1)
b = simple_record(raw_id="uid-a", source_line=1)
c = simple_record(raw_id="uid-b", source_line=1)
check("record_uid deterministic", V7.record_uid_v7(a) == V7.record_uid_v7(b))
check("record_uid changes with raw_id", V7.record_uid_v7(a) != V7.record_uid_v7(c))
ex_a, _ = window_one(a)
ex_b, _ = window_one(b)
check("example_uid deterministic", ex_a[0]["example_uid"] == ex_b[0]["example_uid"])
check("group_uid deterministic", ex_a[0]["group_uid"] == ex_b[0]["group_uid"])

kept, rejected = V7.dedupe_sessions_v7([a, b, c])
check("exact duplicate session removed", len(kept) == 1
      and any(r["reason"] == "duplicate_session" for r in rejected), str(rejected))

d = make_rec([user("Different."), tool_msg("fs_list", path="/x"), obs("x"),
              text("Done.")], raw_id="uid-a", source_line=1)
kept, rejected = V7.dedupe_sessions_v7([a, d])
check("duplicate record UID removed", len(kept) == 1
      and any(r["reason"] == "duplicate_record_uid" for r in rejected), str(rejected))

oh = simple_record(raw_id="cross-oh", dataset_id=V7.OPENHANDS_DS)
wc_messages = [
    user("List /workspace."),
    tool_msg("fs_list", path="/workspace"),
    obs("a.py\nb.py"),
    tool_msg("fs_read", path="/workspace/b.py"),
    obs("print(2)\n"),
    text("Done."),
]
wc = make_rec(wc_messages, raw_id="cross-wc", dataset_id=V7.WHITECIRCLE_DS,
              declared="cc-by-4.0")
kept, rejected = V7.dedupe_sessions_v7([wc, oh])
check("cross-source duplicate keeps higher-priority source",
      len(kept) == 1 and kept[0]["source"] == V7.OPENHANDS_DS
      and any(r["reason"].startswith("cross_source_duplicate") for r in rejected),
      str([(k["source"], r["reason"]) for k in kept for r in rejected]))

examples = []
for i in range(4):
    rec_i = make_rec(simple_messages(), raw_id=f"step-{i}", group_id="same-group")
    e, _ = window_one(rec_i)
    examples.extend(e)
kept, rejected = V7.dedupe_v7(examples)
check("exact step duplicate removed", len(kept) < len(examples)
      and any(r["reason"] == "duplicate_step" for r in rejected), str(rejected))

caps = dict(V7.DEFAULT_CAPS)
caps["openhands_sessions"] = 1
kept, rejected = V7.apply_session_caps_v7(
    [simple_record(raw_id=f"cap-{i}") for i in range(3)], caps)
check("session cap enforced", len(kept) == 1
      and sum(1 for r in rejected if r["reason"] == "session_cap_removed") == 2)
caps = dict(V7.DEFAULT_CAPS)
caps["openhands_examples"] = 2
kept, rejected = V7.apply_example_caps_v7(examples, caps)
check("example cap enforced", len(kept) == 2
      and all(r["reason"] == "example_cap_removed" for r in rejected))

split_examples = []
for g in range(10):
    for i in range(3):
        rec_g = make_rec(simple_messages(), raw_id=f"split-{g}-{i}", group_id=f"group-{g}")
        e, _ = window_one(rec_g)
        split_examples.extend(e)
train, val = V7.split_v7(split_examples, seed=7, val_ratio=0.3)
train_groups = {e["group_uid"] for e in train}
val_groups = {e["group_uid"] for e in val}
check("split is group-disjoint", train_groups.isdisjoint(val_groups))
check("split is deterministic", [e["example_uid"] for e in val]
      == [e["example_uid"] for e in V7.split_v7(split_examples, seed=7, val_ratio=0.3)[1]])
check("split covers every example", len(train) + len(val) == len(split_examples))
check("split assigns a split field", all(e["split"] in ("train", "val") for e in train + val))

# controlled families share a group
fam_a = V7._controlled_record(ask_demo(demo_id="fam-a", scenario_family="shared"), 0)
fam_b = V7._controlled_record(ask_demo(demo_id="fam-b", scenario_family="shared"), 1)
check("controlled scenario family is the split group",
      V7.group_uid_v7(fam_a) == V7.group_uid_v7(fam_b))

# ============================================================ floors
print("\n-- floors and label sources")
def floor_record(raw_id, group_id):
    return make_rec([
        user("Inspect, read and patch the workspace."),
        tool_msg("fs_list", path="/w"),
        obs("a.py"),
        tool_msg("fs_read", path="/w/a.py"),
        obs("print(1)"),
        tool_msg("fs_read", path="/w/b.py"),
        obs("print(2)"),
        tool_msg("ask_user", question="Which file should I patch?"),
    ], raw_id=raw_id, group_id=group_id)


floor_examples = []
for i in range(3):
    e, _ = window_one(floor_record(raw_id=f"floor-{i}", group_id=f"fg-{i}"))
    for x in e:
        x = dict(x)
        x["split"] = "val"
        floor_examples.append(x)
report = V7.floor_report_v7(floor_examples, {"multi_step": 1, "observation_action": 1})
check("floor met counts pass", report["met"] and not report["missing"], str(report))
report = V7.floor_report_v7(floor_examples, {"multi_step": 99})
check("unmet floor fails closed", not report["met"] and "multi_step" in report["missing"])
# Structural manual_arg_repair must not satisfy a manual floor.
structural = dict(floor_examples[0])
structural["behaviors"] = ["manual_arg_repair"]
structural["behavior_label_sources"] = {"manual_arg_repair": "derived_structural"}
report = V7.floor_report_v7([structural], {"manual_arg_repair": 1})
check("structural candidate does not satisfy manual floor",
      not report["met"] and "manual_arg_repair" in report["missing"], str(report))
structural["behavior_label_sources"]["manual_arg_repair"] = "manual_review"
report = V7.floor_report_v7([structural], {"manual_arg_repair": 1})
check("manual review satisfies manual floor", report["met"], str(report))
# Validation representation / waiver.
multi = next(e for e in floor_examples if "multi_step" in (e.get("behaviors") or []))
val_ex = dict(multi)
val_ex["split"] = "val"
report = V7.floor_report_v7([val_ex], {"multi_step": 1})
check("floor represented in validation passes", report["met"], str(report))
train_examples = []
for ex in floor_examples:
    ex = dict(ex)
    ex["split"] = "train"
    train_examples.append(ex)
report = V7.floor_report_v7(train_examples, {"multi_step": 1})
check("floor absent from validation is reported",
      "multi_step" in report["val_missing"], str(report))
report = V7.floor_report_v7([dict(multi, split="train")], {"multi_step": 1})
check("single-group source gets a validation waiver",
      not report["val_missing"] and report["waivers"], str(report))

# ============================================================ controlled validation
print("\n-- controlled demonstration validation")
record, problems = V7.validate_controlled_demo_v7(controlled_demo(), 0, V7.load_bench_texts_v7(BENCH))
check("valid controlled demo accepted", record is not None and not problems, str(problems))
record, problems = V7.validate_controlled_demo_v7(controlled_demo(reviewers=["rev-1"]), 0)
check("one reviewer rejected", record is None and "needs_two_distinct_reviewers" in problems)
record, problems = V7.validate_controlled_demo_v7(controlled_demo(authorship="model"), 0)
check("non-human authorship rejected", record is None and "not_human_authored" in problems)
record, problems = V7.validate_controlled_demo_v7(controlled_demo(model_generated=True), 0)
check("model-generated label rejected", record is None
      and "model_generated_label_forbidden" in problems)
record, problems = V7.validate_controlled_demo_v7(
    controlled_demo(behaviors=["unknown"]), 0)
check("unknown behavior rejected", record is None and "unknown_behavior" in problems)
record, problems = V7.validate_controlled_demo_v7(
    controlled_demo(messages=[user("x"), {"role": "system", "content": "y"}]), 0)
check("system message rejected", record is None and any("bad_message_role" in p for p in problems))
record, problems = V7.validate_controlled_demo_v7(
    controlled_demo(messages=[
        user("x"),
        {"role": "assistant", "content": "",
         "tool_calls": [call("fs_read", path="/a"), call("fs_read", path="/b")]},
        obs("a"), obs("b"), text("done"),
    ]), 0)
check("multi-call target rejected", record is None and any("multi_call_target" in p for p in problems))
record, problems = V7.validate_controlled_demo_v7(
    controlled_demo(messages=[user("x"), tool_msg("finish", summary="word " * 41)]), 0)
check("long controlled finish rejected", record is None and "finish_not_concise" in problems)
record, problems = V7.validate_controlled_demo_v7(
    controlled_demo(verified_success=False), 0)
check("finish without verified success rejected", record is None
      and "finish_without_verified_success" in problems)
record, problems = V7.validate_controlled_demo_v7(
    controlled_demo(messages=[user("List the files in D:\\workspace\\reports."), text("ok")]), 0,
    V7.load_bench_texts_v7(BENCH))
check("benchmark text rejected", record is None and "benchmark_text_detected" in problems)
record, problems = V7.validate_controlled_demo_v7(
    controlled_demo(behaviors=["manual_recovery"],
                    recovery_label={"status": "verified_recovery"}), 0)
check("invalid recovery label rejected", record is None
      and any(p.startswith("bad_recovery_label") for p in problems), str(problems))

# load_controlled_v7 fail-closed
try:
    V7.load_controlled_v7(os.path.join(TMP, "missing-controlled"), BENCH)
    check("missing controlled dir fails closed", False)
except V7.V7GateError:
    check("missing controlled dir fails closed", True)
empty_dir = os.path.join(TMP, "empty-controlled")
os.makedirs(empty_dir, exist_ok=True)
try:
    V7.load_controlled_v7(empty_dir, BENCH)
    check("empty controlled dir fails closed", False)
except V7.V7GateError:
    check("empty controlled dir fails closed", True)
good_dir = os.path.join(TMP, "good-controlled")
os.makedirs(good_dir, exist_ok=True)
w_jsonl(os.path.join(good_dir, "demos.jsonl"), [controlled_demo(), ask_demo()])
loaded = V7.load_controlled_v7(good_dir, BENCH)
check("controlled loader returns records and reviewers",
      len(loaded["records"]) == 2 and len(loaded["reviewers"]) == 2
      and "terminal_ask_user" in loaded["behaviors"], str(loaded["behaviors"]))
dup_dir = os.path.join(TMP, "dup-controlled")
os.makedirs(dup_dir, exist_ok=True)
w_jsonl(os.path.join(dup_dir, "demos.jsonl"), [controlled_demo(), controlled_demo()])
try:
    V7.load_controlled_v7(dup_dir, BENCH)
    check("duplicate demo id fails closed", False)
except V7.V7GateError as exc:
    check("duplicate demo id fails closed", any("duplicate_demo_id" in e for e in exc.errors))

# ============================================================ contamination
print("\n-- benchmark contamination")
bench_texts = V7.load_bench_texts_v7(BENCH)
hits = V7.text_bench_hits_v7(["Please list the files in D:\\workspace\\reports."], bench_texts)
check("exact/near bench text detected", bool(hits), str(hits))
hits = V7.text_bench_hits_v7(["Summarize the release notes."], bench_texts)
check("clean text not flagged", not hits, str(hits))
examples, _ = window_one(make_rec([user("List the files in D:\\workspace\\reports."),
                                   tool_msg("ask_user", question="Which report?")],
                                  raw_id="bench"))
contam = V7.bench_contamination_v7(examples, BENCH)
check("contamination report fails on a hit", not contam["ok"] and contam["hits"], str(contam))
clean_examples, _ = window_one(simple_record(raw_id="clean"))
check("contamination report clears clean examples",
      V7.bench_contamination_v7(clean_examples, BENCH)["ok"])
try:
    V7.load_bench_texts_v7(None)
    missing_bench = False
except V7.V7GateError as exc:
    missing_bench = any("bench_dir_missing" in str(e) for e in exc.errors)
check("missing bench directory fails closed", missing_bench)

# ============================================================ assemble integration
print("\n-- assemble_v7 gates")
def fixture_source(records, dataset_id=V7.OPENHANDS_DS, revision="rev-oh"):
    return {
        "dataset_id": dataset_id,
        "revision": revision,
        "decision": fixture_decision(dataset_id, revision, "cc-by-4.0"),
        "adapter": lambda **kw: (list(records), []),
        "args": {},
        "raw_rows": len(records),
    }


controlled_bundle = {
    "records": [V7._controlled_record(ask_demo(), 0), V7._controlled_record(no_tool_demo(), 1)],
    "rejected": [],
    "files": [os.path.join(good_dir, "demos.jsonl")],
    "reviewers": ["rev-1", "rev-2"],
    "behaviors": ["terminal_ask_user", "no_tool"],
}
# Production floors are exercised through build_corpus_v7; the mechanics below
# use an empty floor set so a two-example synthetic corpus can pass the other
# gates. Restore immediately afterwards.
ORIG_DEFAULT_FLOORS = V7.DEFAULT_FLOORS
V7.DEFAULT_FLOORS = {}

report = V7.assemble_v7(
    {"openhands": fixture_source([simple_record(raw_id="assemble-1")])},
    TOK, controlled=controlled_bundle, caps={}, floors={}, seed=7, val_ratio=0.06,
    bench_dir=BENCH, allow_fixtures=True)
check("assemble returns train/val and controlled examples",
      report["examples"] and report["train"] and report["val"]
      and any(e["dataset_id"] == V7.CONTROLLED_DATASET_ID for e in report["examples"]))
check("assemble keeps all example UIDs unique",
      len({e["example_uid"] for e in report["examples"]}) == len(report["examples"]))
check("assemble split is group-disjoint",
      {e["group_uid"] for e in report["train"]}.isdisjoint({e["group_uid"] for e in report["val"]}))

try:
    V7.assemble_v7(
        {"openhands": fixture_source([simple_record(raw_id="assemble-floor")])},
        TOK, controlled={"records": [], "rejected": [], "files": [], "reviewers": [],
                         "behaviors": []},
        caps={}, floors={"terminal_ask_user": 1}, bench_dir=BENCH, allow_fixtures=True)
    check("missing controlled floor fails closed", False)
except V7.V7GateError as exc:
    check("missing controlled floor fails closed",
          any("controlled floor unmet" in e or "controlled demonstrations produced zero" in e
              for e in exc.errors), str(exc.errors))

try:
    V7.assemble_v7(
        {"openhands": fixture_source([simple_record(raw_id="assemble-bench")],
                                     dataset_id=V7.OPENHANDS_DS)},
        TOK, controlled=controlled_bundle, caps={}, floors={}, bench_dir=BENCH,
        allow_fixtures=True)
    check("clean assemble does not falsely flag contamination", True)
except V7.V7GateError:
    check("clean assemble does not falsely flag contamination", False)

# quarantined decision is refused before the adapter
quarantine = {
    "dataset_id": "MaxDevv/real-pi-coding-agent-traces-sessions",
    "revision": "rev-q",
    "declared_license": "other",
    "decision": "QUARANTINE",
    "status": "QUARANTINE",
    "conditions": [],
    "reason": "unresolved upstream rights",
    "evidence": [],
    "fixture": False,
}
try:
    V7.assemble_v7(
        {"bad": {"dataset_id": quarantine["dataset_id"], "revision": "rev-q",
                 "decision": quarantine, "adapter": lambda **kw: ([], []), "args": {}}},
        TOK, controlled=controlled_bundle, caps={}, floors={}, bench_dir=BENCH,
        allow_fixtures=True)
    check("quarantined source refused", False)
except LIC.QuarantineError:
    check("quarantined source refused", True)

# fixture decision refused unless explicitly allowed
try:
    V7.assemble_v7(
        {"openhands": fixture_source([simple_record(raw_id="fixture-no")])},
        TOK, controlled=controlled_bundle, caps={}, floors={}, bench_dir=BENCH,
        allow_fixtures=False)
    check("fixture decision refused in production mode", False)
except LIC.LicenseError:
    check("fixture decision refused in production mode", True)

# duplicate example UID after dedupe
orig_window = V7.window_record_v7
state = {"done": False}
def dup_window(rec, tok, **kw):
    examples, rejected = orig_window(rec, tok, **kw)
    if examples and not state["done"]:
        state["done"] = True
        clone = dict(examples[0])
        clone["completion_text"] = clone["completion_text"] + " extra"
        return examples + [clone], rejected
    return examples, rejected
V7.window_record_v7 = dup_window
try:
    V7.assemble_v7(
        {"openhands": fixture_source([simple_record(raw_id="dup-uid")])},
        TOK, controlled=controlled_bundle, caps={}, floors={}, bench_dir=BENCH,
        allow_fixtures=True)
    check("duplicate example UID fails closed", False)
except V7.V7GateError as exc:
    check("duplicate example UID fails closed",
          any("duplicate example_uid" in e for e in exc.errors), str(exc.errors))
finally:
    V7.window_record_v7 = orig_window

# group overlap
orig_split = V7.split_v7
V7.split_v7 = lambda examples, seed=7, val_ratio=0.06: (list(examples), list(examples))
try:
    V7.assemble_v7(
        {"openhands": fixture_source([simple_record(raw_id="overlap")])},
        TOK, controlled=controlled_bundle, caps={}, floors={}, bench_dir=BENCH,
        allow_fixtures=True)
    check("group overlap fails closed", False)
except V7.V7GateError as exc:
    check("group overlap fails closed",
          any("group split overlap" in e for e in exc.errors), str(exc.errors))
finally:
    V7.split_v7 = orig_split

V7.DEFAULT_FLOORS = ORIG_DEFAULT_FLOORS

# ============================================================ verify
print("\n-- artifact verification")
rows, _ = window_one(simple_record(raw_id="verify-1", group_id="vg-1", fixture=False))
rows2, _ = window_one(simple_record(raw_id="verify-2", group_id="vg-2", fixture=False))
rows = [dict(e) for e in rows]
rows2 = [dict(e) for e in rows2]
for e in rows:
    e["split"] = "train"
for e in rows2:
    e["split"] = "val"
all_rows = rows + rows2
out = write_corpus_dir("verify-ok", all_rows, rows, rows2)
result = V7.verify_v7(out)
check("valid artifact tree verifies", result["ok"], str(result["errors"]))

# tamper corpus
tamper = write_corpus_dir("verify-tamper", all_rows, rows, rows2)
with open(os.path.join(tamper, "v7_corpus.jsonl"), "a", encoding="utf-8") as fh:
    fh.write("\n")
result = V7.verify_v7(tamper)
check("artifact hash mismatch detected", not result["ok"]
      and any("size_mismatch" in e or "sha256_mismatch" in e for e in result["errors"]),
      str(result["errors"]))

# duplicate UID
dup_rows = [dict(all_rows[0]), dict(all_rows[0])]
dup_rows[0]["split"] = "train"
dup_rows[1]["split"] = "val"
out = write_corpus_dir("verify-dup", dup_rows, [dup_rows[0]], [dup_rows[1]])
result = V7.verify_v7(out)
check("duplicate example UID detected", not result["ok"]
      and any("duplicate example_uid" in e for e in result["errors"]), str(result["errors"]))

# group overlap
overlap_rows = [dict(all_rows[0]), dict(all_rows[0])]
overlap_rows[0]["split"] = "train"
overlap_rows[1]["split"] = "val"
overlap_rows[1]["example_uid"] = V7.example_uid_v7(
    overlap_rows[1]["record_uid"], int(overlap_rows[1]["target_index"]),
    "different-target-sha")
out = write_corpus_dir("verify-overlap", overlap_rows, [overlap_rows[0]], [overlap_rows[1]])
result = V7.verify_v7(out)
check("train/val group overlap detected", not result["ok"]
      and any("group overlap" in e for e in result["errors"]), str(result["errors"]))

# missing license
no_license = dict(all_rows[0])
no_license.pop("license", None)
no_license.pop("license_decision", None)
out = write_corpus_dir("verify-license", [no_license], [no_license], [])
result = V7.verify_v7(out)
check("missing license detected", not result["ok"]
      and any("missing_license" in e for e in result["errors"]), str(result["errors"]))

# quarantined source
quarantined = dict(all_rows[0])
quarantined["dataset_id"] = "MaxDevv/real-pi-coding-agent-traces-sessions"
out = write_corpus_dir("verify-quarantine", [quarantined], [quarantined], [])
result = V7.verify_v7(out)
check("quarantined source detected", not result["ok"]
      and any("quarantined_source" in e for e in result["errors"]), str(result["errors"]))

# fixture licence can never verify
fixture_rows, _ = window_one(simple_record(raw_id="verify-fixture", fixture=True))
out = write_corpus_dir("verify-fixture", fixture_rows, fixture_rows, [])
result = V7.verify_v7(out)
check("fixture licence detected", not result["ok"]
      and any("fixture_license" in e for e in result["errors"]), str(result["errors"]))

# empty target
empty = dict(all_rows[0])
empty["completion_text"] = "  "
out = write_corpus_dir("verify-empty", [empty], [empty], [])
result = V7.verify_v7(out)
check("empty target detected", not result["ok"]
      and any("empty_target" in e for e in result["errors"]), str(result["errors"]))

# token overflow
overflow = dict(all_rows[0])
overflow["total_tokens"] = V7.MAX_TOTAL_TOKENS + 1
out = write_corpus_dir("verify-overflow", [overflow], [overflow], [])
result = V7.verify_v7(out)
check("token overflow detected", not result["ok"]
      and any("total_too_long" in e for e in result["errors"]), str(result["errors"]))

# missing controlled reviewers
out = write_corpus_dir("verify-reviewers", all_rows, rows, rows2,
                       manifest_extra={"controlled_demos": {"records": 1, "reviewers": ["only"]}})
result = V7.verify_v7(out)
check("missing controlled reviewer sign-off detected", not result["ok"]
      and any("controlled reviewer" in e for e in result["errors"]), str(result["errors"]))

# missing manifest
result = V7.verify_v7(os.path.join(TMP, "does-not-exist"))
check("missing manifest detected", not result["ok"]
      and any("missing:" in e for e in result["errors"]), str(result["errors"]))

# ============================================================ retention
print("\n-- retention report")
retention = V7.retention_report_v7(
    all_rows, rows, rows2,
    [{"source": V7.OPENHANDS_DS, "reason": "completion_too_long"},
     {"source": V7.OPENHANDS_DS, "reason": "context_too_long"},
     {"source": V7.OPENHANDS_DS, "reason": "duplicate_session"}],
    {"openhands": {"raw_rows": 10, "adapter_accepted": 4,
                   "adapter_rejected_by_reason": {"resolved_not_1": 6}}})
check("retention totals and reasons present",
      retention["totals"]["rejected"] == 3
      and retention["totals"]["rejected_by_reason"]["completion_too_long"] == 1
      and retention["per_source"]["openhands"]["raw_rows"] == 10)
check("retention final train/val counts present",
      retention["totals"]["final_train"] == len(rows)
      and retention["totals"]["final_val"] == len(rows2))

print("\n" + ("ALL PASS" if not FAILS else f"{len(FAILS)} FAILURES: {FAILS}"))
sys.exit(0 if not FAILS else 1)
