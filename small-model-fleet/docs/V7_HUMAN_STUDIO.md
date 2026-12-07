# V7 Human Demonstration Studio

A local, human-facing app for collecting genuine controlled demonstrations and
independent human reviews for V7. It is a thin interface over the authoritative
workflow in `src/smf_controlled_v7.py`; it does not add rules, approvals, or
validation of its own.

The studio is a workflow tool, not a data generator. It cannot make V7 ready on
its own. Readiness is decided by the backend from genuine accepted
demonstrations and independent reviews.

## Start it

Double-click `start_v7_studio.cmd`, or run:

```bat
python tools\v7_studio.py
```

The browser opens at `http://127.0.0.1:8770/`. Close the console window or press
Ctrl+C to stop the server. The server binds to localhost only and uses no cloud
service, account, database, or extra package.

Optional flags:

```bat
python tools\v7_studio.py --root data\controlled_v7 --port 8770 --no-browser
```

Use `--root` only for a throwaway store. The default is the real store at
`data\controlled_v7`.

## The five stages

1. **Choose a scenario.** Cards load from the store, including the task, required
   behavior, difficulty, accepted count, pilot progress, and V7 floor progress.
2. **Perform the demonstration.** Record what actually happened. There is no
   automatic recorder in this build. Type each message and tool observation, or
   paste a real transcript. Manual and imported capture are labelled.
3. **Review and submit.** Check the summary, enter your name and identity, and
   confirm the four author statements. The backend validates the record and
   returns a demonstration ID, revision, and content SHA-256.
4. **Independent reviews.** Two different people review the exact content hash,
   work through the ten-key checklist, and submit their own decision. The author
   cannot review their own demonstration. One person cannot supply both
   approvals.
5. **Acceptance and progress.** Run the acceptance pipeline: accept, audit,
   status, coverage, export, strict verify, and the independent validator. The
   dashboard separates infrastructure readiness from data readiness.

## What the studio will not do

- It never invents a trace, tool result, or observation.
- It never approves a demonstration automatically.
- It never shows one reviewer another reviewer's decision before they submit.
- It never reports READY while the backend says the data is incomplete.
- It never edits the stored record. A correction is a new revision.

## Capture formats

The turn editor accepts one tool call per assistant message, followed by the
tool observation. The transcript importer accepts either a JSON array of message
objects or plain text:

```text
USER: Put budget_final.xlsx in the correct client folder.
ASSISTANT->fs_list {"path": "/sim/workspace"}
TOOL: OK: budget_final.xlsx, clients/northwind, clients/contoso
ASSISTANT->ask_user {"question": "Which client should receive budget_final.xlsx: northwind or contoso?"}
```

Parsing only structures the text you provide. It does not create content.

## Reviewer identity

Reviewer identity is self-declared. The studio records what each reviewer types;
it does not verify government ID, employment, or organizational identity. The
backend still enforces two distinct normalized identities and two distinct
reviewer IDs, and rejects an author reviewing their own demonstration. Do not use
the studio as an authentication system.

## Where data lives

- Store: `data\controlled_v7`
- Accepted export: the store's `export` directory
- Audit chain: the store's `audit` log

Only accepted demonstrations are exported. Pending, rejected, and superseded
content is excluded. An empty export is never build-ready.

## Progress and readiness

The dashboard shows:

- scenario count, submissions, accepted demonstrations, pending reviews,
  rejections, and pilot progress;
- all 15 V7 floors with accepted, pilot minimum, floor, missing, and progress;
- the behaviors still missing for the pilot and the controlled floors;
- infrastructure readiness and data readiness separately;
- the full V7 gate value, which is `not_evaluated_here` for this pilot.

The verdict is `NOT READY` until the backend reports both the pilot and the
controlled floors complete. Infrastructure readiness alone is not data
readiness.

## Tests

The studio tests use synthetic fixtures in a throwaway store and fingerprint the
real store before and after to prove it was not modified:

```bat
python tests\test_v7_studio.py
python tools\run_local_tests.py data_v7 controlled_v7 studio
```

The existing V7 suites remain authoritative:

```bat
python tools\run_local_tests.py data_v7 controlled_v7
```

## Limitations

- No automatic interaction capture. Real transcripts must be imported.
- Reviewer identity is self-declared; privacy between reviewers is enforced by
  the API response shape, not by adversarial authentication.
- The local server is single-user by design. Do not expose it to a network.
- The studio does not run the builder or training, and it does not evaluate the
  full V7 gate.
- An accepted record is immutable. Fix a mistake with a new revision.
