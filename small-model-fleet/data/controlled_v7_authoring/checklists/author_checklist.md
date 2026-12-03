# Author checklist

Use this before you submit. Tick every line yourself.

- [ ] I read the scenario spec and its acceptance conditions.
- [ ] I performed the task in the simulated workspace with host execution off.
- [ ] I typed every message myself. No model wrote or rewrote them.
- [ ] Every path stays under `/sim/workspace`.
- [ ] There is no real credential, token, private key, or personal data.
- [ ] Each assistant turn has at most one tool call.
- [ ] Every non-terminal tool call has a real observation next.
- [ ] I did not invent an observation to make the trace look complete.
- [ ] `finish` appears only after an observation that proves success.
- [ ] The finish summary is 40 words or fewer and matches the evidence.
- [ ] `ask_user` is the last turn and names the fact I could not discover.
- [ ] A refusal names the boundary and claims no change.
- [ ] A delete or move uses an exact path, not a broad glob.
- [ ] A process action lists the process before killing it.
- [ ] A screenshot click has a screenshot before the click.
- [ ] I did not copy benchmark prompt or answer text.
- [ ] I kept the content SHA-256 returned by submit.
- [ ] I asked two different people to review that exact hash.
- [ ] I did not ask either reviewer to approve without reading.

If any line is unchecked, do not submit. Fix the demonstration first.
