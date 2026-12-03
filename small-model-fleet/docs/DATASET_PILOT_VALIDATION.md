# Pilot validation and duplicate detection

Date **2026-11-28**. What was downloaded, how it was checked, and what is wrong with it.
Raw measurements: `data/pilot_analysis_2026-11-28.json`. Script:
`D:\tmp\small-model-fleet\dataset-staging-2026-11-28\analysis\analyze_pilots.py`.

## 1. Environment and method

The host Python has no `pandas`/`pyarrow`, and the project deliberately keeps the host free of
the Kaggle stack. A throwaway venv was created at `D:\tmp\smf-dataset-tools\.venv` and given
`pyarrow 26.0.1` only. Nothing was installed into the project or into `C:`.

```bash
python -m venv D:/tmp/smf-dataset-tools/.venv
D:/tmp/smf-dataset-tools/.venv/Scripts/python.exe -m pip install pyarrow
D:/tmp/smf-dataset-tools/.venv/Scripts/python.exe analysis/analyze_pilots.py
```

Every download used `curl --fail --retry 3` from
`https://huggingface.co/datasets/<id>/resolve/main/<path>`, and every file was SHA-256 hashed
after download. Staging root: `D:\tmp\small-model-fleet\dataset-staging-2026-11-28\`.

## 2. Staged files

| File | Bytes | SHA-256 |
|---|---:|---|
| `terminalbench-trajectories/train-00000-of-00002.parquet` | 114,356,912 | `e95bc8dc9f3e1b2f3c6c383d0a060064205d87e93e9ac9541847d1c511effdfa` |
| `terminalbench-trajectories/train-00001-of-00002.parquet` | 106,636,988 | `00d61614054bedcbadda9974cef30fe1e07d1701e7126edfa210f99840ae99b2` |
| `terminalbench-trajectories/README.md` | 7,159 | `ae72759dce8437d6d6dbfd56331bb68ec558725d4964a9b5aa715d1635a2462d` |
| `swe-hero/train-00000-of-00014.parquet` | 151,791,408 | `5149ba06dc7bcfe2fc01a20036e35cd535fde91840253c15bc070d95cf217be6` |
| `swe-hero/tools.json` | 10,749 | `d0f46e87e8d6b6d4eef8c01d6add2674ecaaff1260e08df5a4c2b162824c593c` |
| `open-swe/openhands-minimax_swe-rebench-v2-00000-of-00018.parquet` | 206,085,165 | `4d917ba86b030b1f5e227222b0bfe5c1e74c696cbde3a05e7085f30601bb7435` |
| `hcompany/index.json` | 5,046,690 | `a8525624049894e1aeb220790ed8c013067a99f2ffdbcb938d5a4cef91f0cf53` |
| `hcompany/001-28b545ae.json` | 133,871 | `c212d8dc121025705c4428204b6d96cdef0a459f3ea21a897189bd055901df9c` |
| `a11y-cua/metadata_1.json` | 4,579 | `d09005eea9f3e7dc1de4074d13d8008e077441bcb5baedab2e9c86dd09d9f169` |
| `a11y-cua/1_explorer.exe.json` | 724 | `ecfe268a788d9ac7c0d2fc221cb15676b528e7ce077d8153fde80d04554179be` |
| `a11y-cua/1_explorer.exe_a11y_tree.json` | 6,266 | `f40ea77a5585893cf887809a1199d9b3f877887ddb7d651fcdb775a6c36eac2b` |
| `a11y-cua/2_chrome.exe.json` | 45,956 | `35c86fe41adef888efe2a0f7a48ffa2faf750565b5633fdc52dbc4c0ee092be9` |
| `a11y-cua/2_chrome.exe_a11y_tree.json` | 4,297 | `43bd1435ae7b3778dfae2d36b1e56d8c9df56d72a20bc8dc351975a95996adab` |
| `a11y-cua/web_tab1.json` | 1,014 | `87878450083b904b632100a9dc7b3fb89f374638fab365e5860be347e48341ff` |
| `cyt1ng-cua-debugger/train.parquet` | 131,726 | `343f8d6762cfcf2b373d9d1b8a7032343f0e37484e86d02fdb9e79f0a0726f88` |
| `cyt1ng-cua-debugger/README.md` | 11,401 | — |
| `procua-sft/manifest_summary.json` | 275 | `52876d085a43209f9ffef295caa59a02f2bb5d5ffdac15915cfaf53833c5fb03` |
| `procua-sft/manifest.jsonl` | 8,600 | `9d2af5334e23eb923b2c06f5db63cdc7dae4918fa3dbfdeb61c4ffb7cfdebcce` |

The Open-SWE file hash equals the Hub LFS oid recorded in the tree API, so the download is
byte-exact against the repository object.

## 3. Measurements

### 3.1 Terminal-Bench trajectories (`yoonholee/terminalbench-trajectories`, Apache-2.0)

| Metric | Value |
|---|---:|
| Trials | 52,104 |
| Trials with a parsable `steps` list | 34,462 |
| Steps | 1,622,075 |
| Tool calls | 1,433,162 |
| Trials with ≥2 calls | 33,488 |
| Trials with an error observation | 22,160 |
| Distinct tool functions | 66 |
| Agents / models | 26 / 49 |
| Reward 0 / 1 | 31,455 / 20,649 (39.6% pass) |
| Non-empty observations | 883,388 |
| Observations that are only a `$xx` pointer | 242,780 (27.5%) |
| Observations with an explicit failure marker | 7,214 |

Schema: each trial is one row; `steps` is a JSON string of `{src, msg, tools, obs}` where
`src` ∈ {user, agent, system} and `tools` is `[{fn, cmd}]`. Example from
`adaptive-rejection-sampler` / `claude-code`:

```
[18] agent tools=[{"fn":"Bash","cmd":"Rscript --vanilla << 'EOF' ..."}]
     obs="Exit code 1\nfile name is missing\n\n[error] tool reported failure"
[20] agent tools=[{"fn":"Bash","cmd":"Rscript << 'EOF' ..."}]
     obs="$40"
```

**Defect:** the observation is a display summary, not the tool output. 27.5% are pointers such
as `$40` into the transcript; the rest are one to three lines. This dataset can teach *what to
call next* and *what a failure looks like*; it cannot teach reading a real observation.

### 3.2 SWE-Hero (`nvidia/SWE-Hero-openhands-trajectories`, CC-BY-4.0)

| Metric | Shard 0 | Full (declared) |
|---|---:|---:|
| Rows | 2,500 | 34,269 (14 shards) |
| Messages per trajectory | 118.6 | — |
| Observations | 144,457 | — |
| Observations with error text | 21,538 (14.9%) | — |
| Trajectories ending in `finish` | 2,500 (100%) | — |
| Trajectories with ≥2 calls | 2,500 (100%) | — |
| Malformed argument JSON | 0 | — |
| Upstream repo licences | BSD-3 1,770 / Apache-2.0 464 / MIT 266 | — |
| Task source | R2E-Gym/R2E-Gym-Subset 2,500 | — |

Tools: `execute_bash`, `think`, `finish`, `str_replace_editor`. **Defect:** every run ends in
`finish` because the teacher was instructed to close that way. A 100% `finish` rate is an
instruction artefact, not a success distribution.

### 3.3 Open-SWE v1.0 (`nvidia/Open-SWE-Traces`, CC-BY-4.0)

Pilot shard `data/openhands/minimax_m25/swe-rebench-v2/train-00000-of-00018.parquet`.

| Metric | Value |
|---|---:|
| Rows in shard | 2,500 |
| Full v1.0 size | 151,219 rows / 13.0 GB |
| Full v2.0 size | 489,109 rows / 37.1 GB parquet (97.9 GB repository) |
| `resolved=1 / 0 / -1` | 853 / 1,102 / 545 |
| Messages per trajectory | 117.5 |
| Observations | 143,178 |
| Observations with error text | 33,663 (23.5%) |
| Trajectories ending in `finish` | 2,500 (100%) |
| `finish` on a run not marked resolved | **1,647** |
| Malformed argument JSON | 0 |
| Tool schemas per row | 4 (`execute_bash`, `think`, `finish`, `str_replace_editor`) |
| Upstream task set | `nebius/SWE-rebench-V2` |

Schema: `messages` (OpenAI-shaped, real tool results), `tools` (list of JSON strings),
`resolved`, `metadata.reference_patch`, `hf_dataset_name`. This is the best-quality text
source found: real observations, real failure text, four scaffolds in v2.0, clean arguments.
**Defect:** `finish` is emitted on failures too, so `resolved == 1` is a mandatory filter.

### 3.4 A11y-CUA (`berkeley-hci/Reduced-A11y-CUA`, CC-BY-4.0)

Session `BLVU/BLVU1/1` is a real Windows recording: task *"Back to the previous webpage"*,
`explorer.exe` then `chrome.exe`, one `key_press` on `Enter` with window bounds and focused
element, cursor at `(653, 681)`, and a 6 KB desktop a11y tree. Across the dataset:
1,320 metadata files, 2,233 `.exe.json` interaction logs, 7,419 desktop a11y trees,
1,329 web logs, 857 HTML snapshots.

**Defect:** there is no tool-call protocol and no screenshot. The observation is an
accessibility tree; the actions are raw key and mouse events. `hotkey`, `scroll`, `drag` and
window switching have no canonical tool, and text-entry events were not confirmed in the
sampled session.

### 3.5 Hcompany / Holo4 (`Hcompany/trajectories`, Apache-2.0)

7,366 trajectories: Holo4 35B A3B 3,687 and Holo4 27B 3,679; benchmarks AutomationBench
3,198, OSWorld 2,198, PinchBench 858, AndroidWorld 691, OSWorld 2 212, Agents' Last Exam 209;
5,062 successes. The sampled 82-step OSWorld 2 rollout uses `wait_desktop`, `click_desktop`,
`hotkey_desktop`, `scroll_desktop`, `shell`, `update_plan`, `write_desktop`, `answer`.

**Defect:** each step's primary observation is a `.webp` screenshot; the text `observation`
field is usually empty. A text-only model sees the thoughts and the actions but not the state.

### 3.6 CyT1ng CUA Debugger (`CyT1ng/cua_debugger_traj`, Apache-2.0)

204 rows, all failed OSWorld trajectories, each with a human root-cause step, taxonomy tag and
suggested correction. The parquet holds annotations only; the messages live in three zips
(0.4–2.6 GB). Useful for error-taxonomy design and evaluation, not for SFT.

### 3.7 ProCUA-SFT (`nvidia/ProCUA-SFT`, CC-BY-4.0)

93,566 synthetic screenshot-action trajectories, 853 GB in 50 `tar.zst` shards, produced by a
Kimi-K2.5 pipeline. Manifest read only. Multimodal and far too large to stage; rejected for the
text worker.

### 3.8 Files that could not be validated

- `xlangai/AgentNet`: the sample paths are Git-LFS pointer files, so no row was read.
- `m-a-p/TerminalTraj` and `Contextbench/Tracebench`: no declared licence, so nothing was
  downloaded.
- `thoughtworks/agentic-coding-trajectories`: derivative licence, not staged.
- `atmike/Computer-Use`: not staged; identical byte size to `markov-ai/computer-use` (see below).

## 4. Duplicate detection

Method: normalize text to lowercase alphanumeric tokens, SHA-256 the normalized string, and
compare sets. Reference sets were built from the existing V6 corpus (149,940 user prompts,
11,502 `shell_run` commands) and the xLAM cache (57,882 queries).

| Comparison | Checked | Exact matches | Reading |
|---|---:|---:|---|
| Pilot first-user prompts vs V6 prompts | 37,686 | 0 | disjoint |
| Pilot first-user prompts vs xLAM queries | 37,686 | 0 | disjoint |
| Terminal-Bench commands vs V6 commands, ≥6 words | 724,808 | 9 | generic `git log --oneline …` |
| Terminal-Bench commands vs V6 commands, all lengths | 1,303,980 | 21,960 | short idioms (`ls`, `cd`, `pytest`) |

The 9 long matches are variants of `git log --oneline --decorate -n 5`, which is a command
idiom, not a copied trajectory. No pilot record duplicates an existing SMF record at the
prompt level.

Two duplicates were found *between candidates*:

1. `atmike/Computer-Use` and `markov-ai/computer-use` both report exactly 313 rows and
   1,003,981,307 parquet bytes. One is CC-BY-NC-4.0, the other claims Apache-2.0. The
   permissive claim is not credible over identical bytes and was not accepted.
2. `thoughtworks/agentic-coding-trajectories` states on its card that it re-packages Nebius
   SWE-rebench, SWE-smith and Klear. Those upstreams are already catalogued; the repackaging
   adds nothing and carries a derivative licence.

## 5. Limits of this validation

- One shard per parquet dataset. Row-level rates are shard estimates, not full-dataset rates.
- Token lengths were not measured with the LFM3 tokenizer in this pass; V4's p95 of 1,978 is
  the only measured reference, and the new sources are longer per message.
- No end-to-end conversion was written. The mapping in `DATASET_COVERAGE_ANALYSIS.md` is a
  design, not tested code.
- No licence text was read beyond the Hub card and repository `LICENSE`; upstream rights for
  SWE-rebench-derived data remain unverified, as they already were for the retained caches.
