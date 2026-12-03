"""Hugging Face dataset discovery tool for Phase 8.

Searches HF datasets across agent-behavior categories, resolves metadata
(licence, size, revision, tags), fetches bounded first-rows for trajectory
shape detection, and writes the ranked catalog used by
DATASET_DISCOVERY.md / DATASET_CATALOG.json.

All HTTP goes through `hf_get` with a D: cache. Bounded samples only: at most
`first_rows` records are fetched per dataset. No bulk downloads happen here -
ingestion is a separate, explicit step (adapters in `smf_data_v5`).
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime, timezone
from typing import Any

import smf_paths
import smf_license as L

PHASE8 = smf_paths.temp_path("phase-8-v4-distillation")
DISCOVERY_DIR = smf_paths.temp_path("phase-8-v4-distillation", "discovery")
CACHE_DIR = os.path.join(DISCOVERY_DIR, "hf_cache")
DATA_CACHE = smf_paths.temp_path("data-cache")

API_DATASETS = "https://huggingface.co/api/datasets"


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")

CATEGORIES = [
    "pi agent", "pi-computer-use", "pi sessions",
    "coding agent trajectory", "agentic coding trajectories",
    "terminal agent", "terminal tasks", "terminal-bench",
    "tool calling agent", "function calling agent", "tool use trajectories",
    "computer use agent", "computer use traces",
    "planning agent", "agentic planner",
    "swe agent trajectories", "coding traces",
    "agent trajectory", "autonomous agent dataset",
]

EXTRA_IDS = [
    "thoughtworks/agentic-coding-trajectories",
    "openbmb/UltraData-SFT-Agent-2609",
    "Adorg/ToolBench",
    "TMaxxx/agent-task-terminal-lego-15k-v1.1",
    "nvidia/Nemotron-RL-Agentic-Terminal-Pivot-v1",
    "thomasmustier/pi-computer-use-sessions",
    "MaxDevv/real-pi-coding-agent-traces-sessions",
    "Nexlab/fable5-agentic-coding-sft",
]

LICENSE_CLASS = {
    "apache-2.0": "APPROVED", "mit": "APPROVED", "bsd-2-clause": "APPROVED",
    "bsd-3-clause": "APPROVED", "cc-by-4.0": "APPROVED_WITH_CONDITIONS",
    "cc0-1.0": "APPROVED_WITH_CONDITIONS", "isc": "APPROVED",
    "cc-by-sa-4.0": "APPROVED_WITH_CONDITIONS",
    "gpl-3.0-only": "REJECTED", "agpl-3.0-only": "REJECTED", "gpl-2.0-only": "REJECTED",
    "cc-by-nc-4.0": "RESEARCH_ONLY", "cc-by-nc-sa-4.0": "RESEARCH_ONLY",
    "cc-by-nc-1.0": "RESEARCH_ONLY",
    "apache-1.0": "REJECTED", "gpl": "REJECTED", "lgpl": "APPROVED_WITH_CONDITIONS",
}

SIZE_HINTS = {
    "tiny": (0, 50_000), "small": (50_000, 500_000), "medium": (500_000, 5_000_000),
    "large": (5_000_000, 50_000_000), "very large": (50_000_000, None),
}


def hf_get(url: str, timeout: int = 30) -> Any | None:
    os.makedirs(CACHE_DIR, exist_ok=True)
    import hashlib
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20] + ".json"
    path = os.path.join(CACHE_DIR, key)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    req = urllib.request.Request(url, headers={"User-Agent": "smf-discovery/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8", "replace") or "null")
    except Exception:
        return None
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(body, fh)
    return body


def hf_search(query: str, limit: int = 50) -> list[dict]:
    q = urllib.request.quote(query)
    rows = hf_get(f"{API_DATASETS}?search={q}&limit={limit}", timeout=30)
    return rows or []


def dataset_metadata(ds_id: str) -> dict:
    return hf_get(f"https://huggingface.co/api/datasets/{ds_id}", timeout=30) or {}


def dataset_readme(ds_id: str) -> str:
    for path in (f"https://huggingface.co/datasets/{ds_id}/resolve/main/README.md",
                 f"https://huggingface.co/datasets/{ds_id}/raw/main/README.md",
                 f"https://huggingface.co/datasets/{ds_id}/blob/main/README.md"):
        req = urllib.request.Request(path, headers={"User-Agent": "smf-discovery/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                text = r.read().decode("utf-8", "replace")
                if text and len(text) > 20:
                    return text
        except Exception:
            continue
    return ""


def dataset_first_rows(ds_id: str, n: int = 5) -> list[dict]:
    for path in (f"https://datasets-server.huggingface.co/rows?dataset={ds_id}&config=default&split=train&offset=0&length={n}",
                 f"https://datasets-server.huggingface.co/first-rows?dataset={ds_id}&config=default&split=train",
                 f"https://datasets-server.huggingface.co/first-rows?dataset={ds_id}"):
        data = hf_get(path, timeout=30)
        if isinstance(data, dict):
            return data.get("rows", [])[:n]
    return []


def classify_license(row: dict, readme: str, declared_notes: dict) -> dict:
    """Classify the *declared* licence. Never grant permission from 'other'.

    A Hugging Face licence field is evidence, not rights. When any field says
    ``other`` the result is QUARANTINE and a README line cannot override it.
    """
    card = row.get("cardData") or {}
    candidates: list[str] = []
    for candidate in [card.get("license"), (card.get("licenses") or [None])[0]]:
        if isinstance(candidate, str) and candidate.strip():
            candidates.append(candidate.strip().lower())
    for t in row.get("tags") or []:
        if t.startswith("license:"):
            candidates.append(t[len("license:"):].strip().lower())
    source = "cardData.tags" if candidates else "none"
    if not candidates and readme:
        import re
        for m in re.finditer(r"(?im)^license[:\s]+(.+)$", readme):
            cand = m.group(1).strip().lower()
            if cand and cand not in ("see below", "the license"):
                candidates.append(cand)
                source = "README"
                break

    lic = candidates[0] if candidates else None
    if any(L.normalize_license(c) == "other" for c in candidates):
        return {"name": "other", "status": "QUARANTINE", "source": source,
                "evidence": {"declared": candidates, "rule": "other is never approving"}}

    if lic is None:
        status = "UNKNOWN"
    else:
        status = LICENSE_CLASS.get(lic, "UNKNOWN")
    return {"name": lic, "status": status, "source": source,
            "evidence": {"declared": candidates}}



def trajectory_hints(rows: list[dict]) -> dict:
    roles, tools, obs, errs, users, finals, turns = set(), set(), 0, 0, 0, 0, 0
    ends_with_tool = False
    for row in rows:
        rec = (row.get("item", {}).get("record") or row.get("record")
               or row.get("row", {}) or row or {})
        # datasets-server shape: row["row"]["messages"] or row["item"]["messages"]
        msgs = rec.get("messages") or []
        if not msgs:
            # pi session shape
            msgs = [obj.get("message") for obj in [rec] if obj.get("message")]
        turns += len(msgs)
        if msgs and isinstance(msgs[-1], dict) and msgs[-1].get("role") == "tool":
            ends_with_tool = True
        for m in msgs:
            if not isinstance(m, dict):
                continue
            roles.add(m.get("role"))
            for tc in (m.get("tool_calls") or []):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                nm = fn.get("name") or tc.get("name") or tc.get("tool")
                if nm:
                    tools.add(nm)
            if m.get("role") == "user":
                users += 1
            if m.get("role") == "tool":
                obs += 1
                if "error" in (m.get("content") or "").lower():
                    errs += 1
            if m.get("role") == "assistant" and not m.get("tool_calls"):
                finals += 1
    return {
        "roles": sorted(r for r in roles if r),
        "tool_names_seen": sorted(tools)[:12],
        "n_tool_names": len(tools),
        "n_observations": obs,
        "n_error_observations": errs,
        "n_users": users,
        "n_finals_text": finals,
        "n_msgs_total": turns,
        "has_obs": obs > 0,
        "has_errors": errs > 0,
        "ends_with_tool": ends_with_tool,
    }


def size_hint(row: dict) -> str:
    card = row.get("cardData") or {}
    sizes = card.get("size_categories") or []
    if sizes and isinstance(sizes[0], dict):
        sizes = sizes[0].get("tags") or []
    if sizes:
        for name, (lo, hi) in SIZE_HINTS.items():
            if any(s == name or s.lower().startswith(name[:3]) for s in sizes):
                return name
    return "unknown"


def catalog_row(ds_id: str, search_row: dict | None = None, first_rows: int = 5) -> dict:
    meta = dataset_metadata(ds_id)
    # For EXTRA_IDS there is no search row. The API response is the only place
    # the declared licence exists, so use it instead of silently classifying an
    # empty dict as UNKNOWN.
    row = search_row or meta or {}
    card = row.get("cardData") or {}
    if not meta:
        meta = {"_id": row.get("_id", "")}
    lic = classify_license(row, dataset_readme(ds_id), {})
    hints = trajectory_hints(dataset_first_rows(ds_id, first_rows))
    # compute a rough rank score
    size = size_hint(row)
    if meta.get("cardData") or meta.get("downloads"):
        pass
    row_out = {
        "id": ds_id,
        "revision": meta.get("sha") or (row.get("sha") if row else None),
        "license": lic["name"],
        "license_status": lic["status"],
        "license_source": lic["source"],
        "license_evidence": {"declared": (lic.get("evidence") or {}).get("declared", []),
                             "checked_at": now_utc()},
        "size_category": size,
        "size_bytes_est": None,
        "downloads": row.get("downloads") or meta.get("downloads") or 0,
        "likes": row.get("likes") or meta.get("likes") or 0,
        "tags": (row.get("tags") or [])[:10],
        "trajectory_hints": hints,
        "source_type_guess": ("pi" if "pi" in ds_id.lower() else
                              "terminal" if "terminal" in ds_id.lower() or "lego" in ds_id.lower() else
                              "coding" if "coding" in ds_id.lower() or "swe" in ds_id.lower() else
                              "tool_use" if "toolbench" in ds_id.lower() or "function-calling" in ds_id.lower() else
                              "computer_use" if "computer-use" in ds_id.lower() else
                              "planning" if "planner" in ds_id.lower() else
                              "agent_traces" if hints.get("n_tool_names", 0) > 0 and hints.get("has_obs") else
                              "unknown"),
        "cached_locally": any(
            ds_id.replace("/", "_") in d or ds_id in d
            for d in (os.listdir(DATA_CACHE) if os.path.isdir(DATA_CACHE) else [])),
    }
    notes = []
    if lic["status"] == "QUARANTINE":
        notes.append("quarantined from PC-agent corpus: declared licence 'other' or unresolved rights")
    if lic["status"] == "RESEARCH_ONLY":
        notes.append("rejected from PC-agent corpus: research-only license")
    if lic["status"] == "REJECTED":
        notes.append("rejected from PC-agent corpus: non-commercial/incompatible licence")
    if lic["status"] == "UNKNOWN":
        notes.append("licence not resolvable: excluded pending audit")
    if row_out["source_type_guess"] == "tool_use":
        notes.append("generic API function-calling namespace - do not mechanically map to PC tools")
    if hints.get("n_tool_names") == 0 and hints.get("n_users", 0) == 0:
        notes.append("first rows show no tool calls / no user trajectories - low value")
    row_out["notes"] = notes
    row_out["rank_score"] = (
        (10 if lic["status"] in ("APPROVED", "APPROVED_WITH_CONDITIONS") else -50)
        + (hints.get("n_tool_names", 0) > 0) * 10
        + (hints.get("has_obs", False)) * 5
        + hints.get("n_msgs_total", 0) * 0.01
    )
    return row_out


def discover(per_category: int = 25, extra_ids: list[str] | None = None,
             first_rows: int = 5) -> list[dict]:
    """Search HF across categories + extras; build the ranked catalog."""
    catalog: dict[str, dict] = {}
    for q in CATEGORIES:
        rows = hf_search(q, limit=per_category)
        for row in rows:
            ds_id = row.get("id")
            if not ds_id or ds_id in catalog:
                continue
            catalog[ds_id] = catalog_row(ds_id, row, first_rows)
    for ds_id in (extra_ids or []) + EXTRA_IDS:
        if ds_id not in catalog:
            catalog[ds_id] = catalog_row(ds_id, None, first_rows)
    out = sorted(catalog.values(), key=lambda r: (-r["rank_score"], r["id"]))
    return out


def write_catalog(rows: list[dict], out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    cat_path = os.path.join(out_dir, "DATASET_CATALOG.json")
    with open(cat_path, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=2, ensure_ascii=False, default=str)
    lines = [f"# Hugging Face dataset discovery catalog (generated {now_utc()})",
             f"Total: {len(rows)} datasets; approved+acceptable: "
             f"{sum(1 for r in rows if r['license_status'] in ('APPROVED', 'APPROVED_WITH_CONDITIONS'))}", "",
             "| ID | License | Size | Downloads | Trajectory shape | Notes |",
             "|---|---|---|---|---|---|"]
    for r in rows:
        hint = r["trajectory_hints"]
        shape = f"tools={hint.get('n_tool_names', 0)}, obs={hint.get('n_observations', 0)}, users={hint.get('n_users', 0)}"
        notes = "; ".join(r["notes"][:4]) or "-"
        lines.append(f"| `{r['id']}` | {r['license'] or '-'} | {r['size_category']} | "
                     f"{r['downloads']:,} | {shape} | {notes[:160]} |")
    with open(os.path.join(out_dir, "DATASET_DISCOVERY.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"catalog: {len(rows)} datasets -> {cat_path}")


def main() -> int:
    rows = discover(per_category=25)
    write_catalog(rows, PHASE8)
    approved = [r for r in rows if r["license_status"] in ("APPROVED", "APPROVED_WITH_CONDITIONS")]
    with open(os.path.join(PHASE8, "DATASET_DISCOVERY_STATS.json"), "w", encoding="utf-8") as fh:
        json.dump({
            "generated_utc": now_utc(),
            "n_datasets": len(rows),
            "n_approved_or_conditions": len(approved),
            "n_research_only": sum(1 for r in rows if r["license_status"] == "RESEARCH_ONLY"),
            "n_rejected_licence": sum(1 for r in rows if r["license_status"] == "REJECTED"),
            "n_unknown_license": sum(1 for r in rows if r["license_status"] == "UNKNOWN"),
            "n_quarantine": sum(1 for r in rows if r["license_status"] == "QUARANTINE"),
            "by_source_type": dict(__import__("collections").Counter(r["source_type_guess"] for r in rows)),
        }, fh, indent=2)
    print(f"catalog: {len(rows)} datasets, {len(approved)} approved/conditions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
