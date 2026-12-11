# Agentic dataset expansion report

Date **2026-11-28**. Scope: find, evaluate and pilot additional agentic training data for the
LFM3-1.7B PC-agent worker. No training was run; V7 acceptance rules were not touched; no
existing corpus, checkpoint, adapter or experiment was modified.

## 1. Bottom line

1. **The V6 artifact on disk is not trainable as it stands.** `v6_corpus.jsonl` is 149,739
   records and 99.997% of them come from two sources that `data/dataset_decisions.json`
   marks `QUARANTINE` (`fable5` 145,885 + `pi_maxdevv` 3,849; `pi_thomas` 5). Its own
   manifest says something different again (`pi_maxdevv` 1,292, `pi_thomas` 7, `fable5` 1,
   whitecircle 1 — 1,301 total, not 149,739). The V6 *builder* defaults to
   OpenHands/WhiteCircle/Codex/Pi-thomas and explicitly excludes the quarantined two, so the
   file was produced by the earlier V5 path and left in the V6 directory. Treat it as V5.1,
   not as the approved-source corpus.
2. **The approved data has never been converted.** 32,161 real OpenHands trajectories
   (CC-BY-4.0) and 7,777 WhiteCircle Pi traces (CC-BY-4.0) sit in
   `phase-9-v6/raw/` and have never entered a corpus. Rebuilding on them is the highest-value
   data action available and needs no new download.
3. **Three new public sources are worth taking.** Open-SWE-Traces (CC-BY-4.0, 151k/489k rows,
   real observations, multi-scaffold), SWE-Hero (CC-BY-4.0, 34k synthetic teacher
   trajectories, clean `finish`), and Terminal-Bench trajectories (Apache-2.0, 52k trials,
   action-only but the best recovery and tool-diversity signal found).
4. **Windows UI data exists but cannot be used by a text-only 1.7B model as-is.** A11y-CUA is
   real Windows accessibility trees plus interaction events (CC-BY-4.0). Hcompany's Holo4
   trajectories, AgentNet and ProCUA are screenshot-in / click-out. A text model can learn
   the actions, not the observations, so these are `ADAPT` at best and `REJECT` for the
   current interface.
5. **V7 is still blocked on people, not data.** The store holds 3 scenarios, 0 submissions,
   0 reviews, 0 accepted demos. No public dataset can satisfy `terminal_ask_user`, `no_tool`,
   `permission_refusal`, `fs_move`, `fs_delete`, `proc` or `open_app`: those floors accept
   only `controlled_demo` / `manual_review` labels. External data closes `multi_step` and
   `observation_action`; it cannot close the controlled floors.

## 2. How this was checked

- Read the corpus builders, the V4/V5/V6/V7 modules, `dataset_decisions.json`, the Phase 8
  catalogue, the V7 runbook and the existing status docs.
- Re-read every candidate's live Hugging Face metadata on 2026-11-28 (revision, declared
  licence, gating, size) rather than trusting the 2026-11-21 research notes.
- Downloaded bounded pilots to `D:\tmp\small-model-fleet\dataset-staging-2026-11-28\`, hashed
  them, parsed them with `pyarrow` in a throwaway venv at `D:\tmp\smf-dataset-tools`, and
  recorded row-level schemas. No pilot exceeded 221 MB.
- Counted duplicates by normalized SHA-256 against 149,940 V6 user prompts, 11,502 V6 shell
  commands and 57,882 xLAM queries.
- Evidence: `DATASET_PILOT_VALIDATION.md`, `data/pilot_analysis_2026-11-28.json`,
  `analysis/analyze_pilots.py` (reproducible, reads only the staged files).

## 3. Candidate comparison

Field order matches the task brief. Release is the Hub revision read on 2026-11-28.

### 3.1 Identity, licence, size, format, content

| Dataset | Release | Licence | Size | Format | Content |
|---|---|---|---|---|---|
| `nebius/SWE-rebench-openhands-trajectories` | `35455389` | CC-BY-4.0 (declared) | 32,161 rec / 8.25 GB | JSONL | Real OpenHands issue→patch sessions |
| `whitecircle/swe-rebench-v2-glm-5.1-pi-agent-successful-traces` | `0212a89e` | CC-BY-4.0 (declared) | 7,777 rec / 966 MB | JSONL | Real Pi loops on SWE-rebench-v2 |
| `nvidia/SWE-Hero-openhands-trajectories` | `150bc119` | CC-BY-4.0 | 34,269 rec / 2.4 GB, 14 shards | Parquet | Synthetic Qwen3-Coder-480B OpenHands runs, all resolved-style |
| `nvidia/Open-SWE-Traces` | `4fa4c2ae` | CC-BY-4.0 | 151,219 (v1.0) / 489,109 (v2.0); 13.0 / 97.9 GB | Parquet, per-config dirs | Trajectories from 5 scaffolds (claudecode, opencode, openhands, sweagent, minisweagent) |
| `yoonholee/terminalbench-trajectories` | `04e8940f` | Apache-2.0 | 52,104 trials / 221 MB | Parquet, `steps` JSON string | Terminal-Bench 2.0 trials, 26 scaffolds, 49 models |
| `m-a-p/TerminalTraj` | `5c1823f4` | **none declared** | 20,000 rec / 164 MB | Parquet | Docker-aligned terminal trajectories |
| `berkeley-hci/Reduced-A11y-CUA` | `26ee1103` | CC-BY-4.0 | 1,320 sessions / 864 MB (165 GB full) | JSON + HTML trees | Real Windows sessions: a11y trees, click/key events, web DOM |
| `xlangai/AgentNet` | `d76ee50a` | MIT | large; image-first | Parquet + images | Screenshot/pyautogui desktop agent data (OpenCUA) |
| `Hcompany/trajectories` | `ede2a362` | Apache-2.0 | 7,366 traj / 2.0 GB + images | JSON per trajectory | Holo4 27B and Holo4 35B A3B on OSWorld/AutomationBench/PinchBench/AndroidWorld |
| `Contextbench/Tracebench` | `7da2e4f4` | **none declared** | 4,316 rows / 11.7 MB manifest + .tar.zst | Parquet + archives | TerminalBench/SWE-bench trajectories with stage annotations |
| `nvidia/ProCUA-SFT` | `120de7e9` | CC-BY-4.0 | 93,566 traj / 853 GB, 50 shards | `tar.zst` of JSON + screenshots | Synthetic Kimi-K2.5 OSWorld-style rollouts |
| `CyT1ng/cua_debugger_traj` | `bed7e5a3` | Apache-2.0 | 204 annotations / 132 KB + 5.4 GB zips | Parquet + zips | Human root-cause labels on 204 **failed** OSWorld runs |
| `atmike/Computer-Use` | `5d8cbd15` | Apache-2.0 claimed | 313 rec / 1.0 GB | Parquet | Byte-identical to `markov-ai/computer-use` |
| `markov-ai/computer-use` | `65d787d1` | CC-BY-NC-4.0 | 313 rec / 1.0 GB | Parquet | OSWorld screenshots + actions |
| `thoughtworks/agentic-coding-trajectories` | `?` | other (derivative-multi-source) | 15,000 rec / 326 MB | Parquet | Re-packaging of Nebius/SWE-smith/Klear |
| `MaxDevv/real-pi-coding-agent-traces-sessions` | `8c593252` | other | 3,849 used of 21 sources | JSONL | Third-party mirror, unresolved rights |

### 3.2 Trajectories, tool fit, quality, provenance, contamination, verdict

| Dataset | Trajectories (obs/action/result) | Tool fit vs 14-tool namespace | Quality limits | Provenance | Contamination | Verdict |
|---|---|---|---|---|---|---|
| Nebius OpenHands | Full: system/user/assistant/tool, real observations | `execute_bash`→`shell_run`; `str_replace_editor`→partial `fs_*`; `finish`→`finish` | Declared licence only; upstream repo rights unverified | Nebius, real agent runs on SWE-rebench | SWE-bench-adjacent tasks; not our bench | **ACCEPT (already held)** |
| WhiteCircle Pi | Full Pi loops, real observations, success-only | Pi tool names → `shell_run`/`fs_*` by hand | Success-only, no recovery examples | Real Pi runs on SWE-rebench-v2 | same | **ACCEPT (already held)** |
| SWE-Hero | Full, 118.6 msgs avg, 144k observations in shard 0 | `execute_bash`, `str_replace_editor`, `finish`, `think` | Synthetic teacher; 2,500/2,500 end in `finish`, so `finish` is instructed, not earned | Qwen3-Coder-480B over SWE-Gym/R2E-Gym/SWE-rebench | R2E-Gym/SWE-rebench tasks | **ACCEPT with synthetic cap** |
| Open-SWE-Traces | Full, 117.5 msgs avg, 143k observations in shard 0, 23.5% error obs | `execute_bash`, `str_replace_editor`, `finish`, `think`, occasional `fetch` | `finish` on 1,647/2,500 non-resolved runs — must filter by `resolved==1`; declared licence only | NVIDIA, 5 agent scaffolds | SWE-rebench-V2 / Scale-SWE tasks | **ACCEPT, filter resolved** |
| Terminal-Bench traj | Action + short outcome; **27.5% of observations are `$xx` pointers**, rest are 1–3 line summaries | 66 tool names map to `shell_run` / `fs_read` / `fs_write`; `TodoWrite`, `task_tracker` have no equivalent | Observation text is a display summary, not real output; 8,620/26,052 rows have no steps in shard 0 | Community export of the Terminal-Bench 2.0 leaderboard | **Is** a public benchmark; never train if we evaluate on Terminal-Bench | **ADAPT (action/recovery only)** |
| TerminalTraj | Messages present (20k) | terminal-shaped | — | M-A-P; paper exists | — | **REJECT: no licence** |
| A11y-CUA | Yes, but observation is an a11y tree; action is key/click events with real coordinates | click→`ui_click`; typing→`ui_type`; `hotkey`/scroll→no canonical tool | No tool-call protocol; hotkey/scroll/drag unrepresentable; a11y tree is not a screenshot | Berkeley HCI, real Windows users + model runs | none known | **ADAPT (pilot converter), Windows value** |
| AgentNet | Image + pyautogui action | click/type only | Text model cannot see the screen | OpenCUA | OSWorld-style | **REJECT for text SFT** |
| Hcompany / Holo4 | 82-step rollouts, `thought`/`note`/`calls`/`results`, image observations | `shell`→`shell_run`; `click_desktop`→`ui_click`; `write_desktop`→`ui_type`; `update_plan`, `hotkey_desktop`, `scroll_desktop`, `answer` unrepresentable | Observations are screenshots; `observation` text mostly empty | Hcompany, own models, benchmark runs | Public benchmark tasks | **REJECT for text SFT; keep as long-horizon reference** |
| Tracebench | Trajectories inside archives, stage annotations | varies | No licence at all | Contextbench | Benchmarks | **REJECT: no licence** |
| ProCUA-SFT | Yes, screenshot-based, synthetic | pyautogui-shaped | 853 GB; multimodal; synthetic | Kimi-K2.5 pipeline | OSWorld/SpreadsheetBench/Zenodo10K | **REJECT (modality + size)** |
| CyT1ng CUA Debugger | Failure annotations, not messages | none | Needs 5.4 GB of zips to reach trajectories | Human annotation of OSWorld failures | OSWorld failures | **EVAL/analysis only** |
| atmike Computer-Use | same as markov | same | Permissive claim contradicted by identical bytes | re-upload | OSWorld | **QUARANTINE (rights)** |
| markov-ai computer-use | full, image-based | `ui_click`/`ui_type` only | Non-commercial; images | OSWorld rollouts | OSWorld | **QUARANTINE (NC)** |
| thoughtworks | yes | inherited | No independent rights | re-packaging | SWE benchmarks | **QUARANTINE** |
| MaxDevv | yes | Pi-shaped | 21 nested sources, `other` | mirror | mixed | **QUARANTINE (unchanged)** |

## 4. What the pilots actually measured

Full detail in `DATASET_PILOT_VALIDATION.md`. Headlines:

- **Terminal-Bench**: 52,104 trials, 1,622,075 steps, 1,433,162 tool calls, 66 distinct tool
  functions, 33,488 trials with ≥2 calls, 22,160 trials with an error observation. Only 39.6%
  of trials pass, so failures — the recovery signal we lack — are the majority.
- **SWE-Hero**: 2,500 rows in shard 0; 144,457 observations, 14.9% containing error text;
  0 malformed argument JSON; 34,269 rows across 14 shards.
- **Open-SWE v1.0**: 2,500 rows in shard 0; 34.1% resolved; 143,178 observations, 23.5% with
  error text; 0 malformed arguments; 1,647 `finish` calls on non-resolved runs.
- **A11y-CUA**: a real Windows session — `explorer.exe` → `chrome.exe`, `key_press` events
  with modifier state, window bounds, focused element, cursor position, and a full a11y tree.
- **Holo4**: 82 steps with `wait_desktop`, `click_desktop`, `hotkey_desktop`, `shell`,
  `update_plan`, `answer`; a complete long-horizon planning trace, but image-grounded.
- **Duplication**: zero exact prompt matches against V6 or xLAM. Nine generic `git log`
  commands out of 724,808 long Terminal-Bench commands match V6. The corpora are disjoint.

## 5. Recommendations

Ordered by value per unit of work:

1. **Rebuild the V6/V7 corpus from the approved sources before any training.** Use
   `tools/build_corpus_v6.py` with its real defaults (openhands, whitecircle, codex,
   pi_thomas) against the retained raw caches, then verify that the manifest's `sources` block
   equals the corpus's `source` counter. This alone yields 39,938 real trajectories and costs
   no download. It also retires the 99.997%-quarantined artifact.
2. **Add SWE-Hero as a capped synthetic supplement (≈14% of examples; 15% is the hard schema
   maximum, and the policy cap was amended from 10% to 14% on 2026-12-10).** It has the cleanest
   `finish`-after-work signal and 14.9% error observations. Because every run was instructed
   to finish, cap it and never let it dominate the completion distribution.
3. **Add a bounded Open-SWE slice (5–10k rows), `resolved==1` only.** Real observations,
   multi-scaffold tool vocabulary, 23.5% error observations. Filtering on `resolved` removes
   the 66% of runs whose `finish` sits on a failure.
4. **Use Terminal-Bench for action and recovery examples only (≈800 examples).** Never for
   observation interpretation, and never train on it if a future evaluation uses Terminal-Bench.
5. **Pilot one A11y-CUA converter before committing.** Only `ui_click` and `ui_type` are
   representable; `hotkey`, scroll, drag and plan updates would be dropped, and dropping them
   silently is exactly what the brief forbids. This needs a written mapping table first.
6. **Do not pursue the image-first datasets** (AgentNet, ProCUA, Holo4, markov) until there is a
   vision worker. Keeping them in the "candidate" list without that caveat inflates apparent
   coverage.
7. **Keep V7 human-only.** Nothing found satisfies the trusted-only floors, and treating any of
   it as a substitute would weaken the gate.

## 6. Unresolved issues

| # | Issue | Impact | Owner action |
|---|---|---|---|
| 1 | V6 corpus and V6 manifest disagree; corpus is 99.997% quarantined | cannot train on the artifact; status docs are wrong | rebuild, then correct `PROJECT_STATUS.md` |
| 2 | `fable5` and `MaxDevv` are quarantined but supply V5/V6 | 149,734 records are unusable without a rights decision | licence review or drop |
| 3 | OpenHands/WhiteCircle licences are card declarations only, upstream rights unverified | attribution required, redistribution unclear | legal read before publishing a model |
| 4 | SWE-Hero is synthetic and always ends in `finish` | teaching a false completion prior | cap; filter; evaluate against baseline |
| 5 | Open-SWE ends in `finish` even on failures (1,647/2,500) | same risk | `resolved==1` filter mandatory |
| 6 | Terminal-Bench observations are truncated/pointers | cannot teach observation reading | action-only use |
| 7 | A11y-CUA has no canonical tool for hotkey/scroll/drag | silent information loss | publish a mapping table or skip |
| 8 | `atmike/Computer-Use` claims Apache-2.0 over CC-BY-NC bytes | licence laundering risk | quarantine |
| 9 | TerminalTraj and Tracebench declare no licence | unusable | recheck later |
| 10 | ~~`data/dataset_decisions.json` has no entry for any 2026-11-28 candidate~~ **Update 2026-12-10:** all of them now have entries (15 dataset decisions total); `Reduced-A11y-CUA` is `NOT_INGESTED` | permission recorded for the rest | none for the recorded sources; A11y-CUA still needs a mapping decision |
| 11 | V7 floors need 7,392 accepted behaviours, 0 exist | V7 still blocked | human authoring + two reviewers |

## 7. Not done, deliberately

- No GPU job, no kernel push, no training run.
- No full dataset download; the largest staged file is 206 MB.
- No change to `src/smf_data_v7.py`, the V7 floors, the bench, or any frozen file.
- No ingestion into a corpus and no edits to `dataset_decisions.json` — those are approval
  decisions, and this report only supplies the evidence for them.
