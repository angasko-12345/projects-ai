"""Experiment driver: planner baseline for Qwen3.5-4B.

Qwen3.5-4B is a *multimodal* checkpoint (`Qwen3_5ForConditionalGeneration`,
pipeline_tag image-text-to-text). `AutoModelForCausalLM` may not resolve, so the
loader tries several auto classes in order and records which one worked.

The suite is executed with resume support: `SKIP_CASES` lets a slow or interrupted
run continue in a later session without redoing paid work. On resume the earlier
`partial_results.json` is merged back in, so `results.json` covers every case that
has been run, not only the new ones.
"""

import json
import os
import sys
import time
import traceback


def bench_src():
    """Locate the mounted bench dataset regardless of Kaggle's input layout.

    Older images mount a dataset source at /kaggle/input/<slug>; newer ones nest it
    under /kaggle/input/datasets/<owner>/<slug>. Hard-coding either is a time bomb,
    so the directory that actually contains smf_bench.py wins.
    """
    base = "/kaggle/input"
    for root, dirs, files in os.walk(base):
        if "smf_bench.py" in files:
            return root
        if root[len(base):].count(os.sep) >= 4:
            dirs[:] = []
    return None


BENCH_SRC = bench_src()
if BENCH_SRC is None:
    raise SystemExit("smf-bench was not found anywhere under /kaggle/input")
os.environ["SMF_BENCH_ROOT"] = os.path.dirname(BENCH_SRC)  # smf_runner reads this at import time
sys.path.insert(0, BENCH_SRC)
print("bench harness:", BENCH_SRC)

import smf_kaggle as K

CONFIG = {
    "experiment_id": "planner/qwen35-4b-baseline",
    "kernel_id": "wataeshi/smf-qwen35-4b-planner",
    "kernel_version": 1,
    "model_id": "Qwen/Qwen3.5-4B",
    "revision": "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a",
    "suite": "planner",
    "max_new_tokens": 1536,
    "enable_thinking": True,
    "notes": "Unmodified Qwen3.5-4B on frozen planner-v1. Greedy. Thinking is on by default for Qwen3.5; "
             "it is left on so the planner is measured as designed. Cap is 1536 new tokens (lower than the "
             "Qwen3-4B cap of 2048) because this is a multimodal-hybrid stack and decode is the cost driver.",
}

# case ids already completed in an earlier session (resume support)
SKIP_CASES = []

OUT = f"/kaggle/working/{CONFIG['experiment_id'].replace('/', '__')}"
os.makedirs(OUT, exist_ok=True)
T0 = time.time()

print("=" * 78)
print("EXPERIMENT", CONFIG["experiment_id"])
print("=" * 78)


env = K.record_environment()
print(json.dumps(env, indent=2))
K.save(OUT, "environment.json", env)


def load_any_auto_class(model_id, revision, env):
    """Try the auto classes that can host a qwen3_5 multimodal checkpoint."""
    from transformers import AutoConfig, AutoTokenizer
    import transformers

    dt = K.dtype_for(env)
    errors = []
    candidates = []
    for name in ["AutoModelForImageTextToText", "AutoModelForCausalLM", "AutoModelForVision2Seq"]:
        cls = getattr(transformers, name, None)
        if cls is not None:
            candidates.append((name, cls))

    tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision)
    if tokenizer.pad_token_id is None:
        tokenizer.pad_token = tokenizer.eos_token

    cfg = AutoConfig.from_pretrained(model_id, revision=revision)
    declared = getattr(cfg, "architectures", None)
    print("declared architectures:", declared, "| model_type:", getattr(cfg, "model_type", None))

    for name, cls in candidates:
        try:
            print(f"trying {name} ...")
            model = cls.from_pretrained(model_id, revision=revision, dtype=dt, device_map={"": 0})
            model.eval()
            print(f"LOADED with {name}")
            return model, tokenizer, {"loaded_with": name, "declared_architectures": declared}
        except Exception:
            errors.append({name: traceback.format_exc()[-1200:]})
            print(f"{name} failed")
    raise RuntimeError("no auto class could load the checkpoint: " + json.dumps(errors)[:3000])


load_meta = {}
try:
    model, tokenizer, load_meta = load_any_auto_class(CONFIG["model_id"], CONFIG["revision"], env)
except Exception:
    K.save(OUT, "load_failure.json", {"config": CONFIG, "environment": env, "error": traceback.format_exc()})
    print("LOAD FAILED - see load_failure.json")
    # A clean exit makes Kaggle report COMPLETE for a run that never loaded the
    # model. Exit non-zero so the kernel is visibly ERROR.
    sys.exit(1)

from huggingface_hub import HfApi

resolved = None
try:
    resolved = HfApi().model_info(CONFIG["model_id"], revision=CONFIG["revision"]).sha
except Exception:
    pass
if resolved is None and CONFIG["revision"]:
    resolved = CONFIG["revision"]

minfo = {
    "model_id": CONFIG["model_id"],
    "revision_requested": CONFIG["revision"],
    "revision_resolved": resolved,
    "n_params": sum(p.numel() for p in model.parameters()),
    "load": load_meta,
}
print(json.dumps(minfo, indent=2))
K.save(OUT, "model.json", minfo)

gen = K.sb.Generator(model, tokenizer, max_new_tokens=CONFIG["max_new_tokens"],
                  name=CONFIG["model_id"], enable_thinking=CONFIG["enable_thinking"])
smoke = K.smoke_test(gen)
print("SMOKE:", json.dumps(smoke)[:600])
tps = (smoke.get("rec") or {}).get("tokens_per_s")
print("smoke tokens/s:", tps)

def merge_prior_results(prior, skip_ids, config):
    """Merge an earlier session's partial_results.json into this one.

    `SKIP_CASES` only says which cases not to re-run. Without this merge a
    resumed results.json would contain just the new cases while looking like a
    complete suite result. Returns (records, per_case, merged_ids); a missing,
    unreadable or mismatched prior file is ignored rather than trusted.
    """
    if not skip_ids:
        return [], [], set()
    if not isinstance(prior, dict):
        print("resume: no prior partial_results.json; SKIP_CASES will be re-run")
        return [], [], set()
    prior_cfg = prior.get("config") or {}
    if (prior_cfg.get("kernel_id") != config.get("kernel_id")
            or prior_cfg.get("model_id") != config.get("model_id")
            or prior_cfg.get("suite") != config.get("suite")):
        print("resume: prior partial_results.json belongs to a different kernel/model/suite; ignoring it")
        return [], [], set()
    prior_per_case = prior.get("per_case") or []
    if not isinstance(prior_per_case, list):
        prior_per_case = []
    prior_per_case = [c for c in prior_per_case if isinstance(c, dict)]
    done_ids = {c.get("case_id") for c in prior_per_case}
    merged_ids = set(skip_ids) & done_ids
    missing = sorted(set(skip_ids) - done_ids)
    if missing:
        print(f"resume: {len(missing)} SKIP_CASES have no prior result and will be re-run: {missing}")
    prior_records = prior.get("records") or []
    if not isinstance(prior_records, list):
        prior_records = []
    records = [r for r in prior_records if isinstance(r, dict) and r.get("case_id") in merged_ids]
    per_case = [c for c in prior_per_case if c.get("case_id") in merged_ids]
    print(f"resume: merged {len(per_case)} prior cases ({len(records)} records) from partial_results.json")
    return records, per_case, merged_ids


cases_doc, system_prompt, _ = K.runner.load_suite(CONFIG["suite"])
prior = None
prior_path = os.path.join(OUT, "partial_results.json")
if SKIP_CASES and os.path.exists(prior_path):
    try:
        with open(prior_path, encoding="utf-8") as fh:
            prior = json.load(fh)
    except Exception:
        traceback.print_exc()
records, per_case, merged_ids = merge_prior_results(prior, SKIP_CASES, CONFIG)
all_case_ids = [c["id"] for c in cases_doc["cases"]]
todo = [c for c in cases_doc["cases"] if c["id"] not in merged_ids]
print(f"running {len(todo)} of {len(all_case_ids)} cases ({len(merged_ids)} resumed)")

for i, case in enumerate(todo):
    try:
        recs, pcs = K.runner.run_planner_suite(
            gen, cases_doc, [case], system_prompt, max_new_tokens=CONFIG["max_new_tokens"]
        )
    except Exception:
        traceback.print_exc()
        recs, pcs = [], [{"case_id": case["id"], "category": case["category"], "passed": False, "error": True}]
    records.extend(recs)
    per_case.extend(pcs)
    for r in recs:
        print(f"[{i+1}/{len(todo)}] {r['case_id']} passed={r['passed']} fails={r['failures']} "
              f"lat={r.get('latency_s')}s tok={r.get('completion_tokens')} tps={r.get('tokens_per_s')} "
              f"truncated={r.get('truncated')}")
    K.save(OUT, "partial_results.json", {
        "config": CONFIG, "model": minfo, "environment": env,
        "completed_case_ids": [c["case_id"] for c in per_case],
        "progress": f"{len(per_case)}/{len(all_case_ids)}",
        "metrics": K.runner.suite_metrics(records, per_case),
        "per_case": per_case, "records": records,
        "elapsed_s": round(time.time() - T0, 1),
    })

metrics = K.runner.suite_metrics(records, per_case)
metrics["suite"] = cases_doc.get("suite")
metrics["suite_version"] = cases_doc.get("version")
completed_ids = {c["case_id"] for c in per_case}
missing_ids = sorted(set(all_case_ids) - completed_ids)
metrics["partial_suite"] = bool(missing_ids)
metrics["missing_case_ids"] = missing_ids
metrics["resumed_case_ids"] = sorted(merged_ids)

payload = {
    "schema_version": K.RESULT_SCHEMA_VERSION,
    "provenance": K.provenance(CONFIG, minfo, env),
    "config": CONFIG,
    "model": minfo,
    "environment": env,
    "load": load_meta,
    "smoke_test": smoke,
    "metrics": metrics,
    "per_case": per_case,
    "records": records,
    "peak_process_ram_gb": K.peak_ram_gb(),
    "elapsed_s": round(time.time() - T0, 1),
}
K.save(OUT, "results.json", payload)
K.save(OUT, "per_case.json", per_case)

print("\n===== RAW ANSWERS =====")
for r in records:
    print(f"\n--- {r['case_id']} ({r['category']}) passed={r['passed']} parse={r['parse_status']}")
    print("FAILS:", r["failures"])
    print("ANSWER:", (r.get("answer") or "")[:800].replace("\n", " "))

K.print_summary(CONFIG["experiment_id"], metrics)
