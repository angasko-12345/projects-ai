# Reviewer checklist

Review the messages and the cited scenario hash. Do not approve from the
author's summary. You are approving the exact content SHA-256 in front of you.

- [ ] `human_authored_confirmed`: the messages read as a person performing the
      task, not pasted model output.
- [ ] `scenario_matches_spec`: the demonstration follows the cited spec and hash.
- [ ] `tool_arguments_correct`: every call uses valid arguments and the exact
      path, app, or PID in the scenario.
- [ ] `observations_plausible`: each observation matches what the action would
      produce, including empty output and errors.
- [ ] `lifecycle_correct`: ask, no-tool, refusal, and finish timing is right.
- [ ] `completion_truthful`: the final claim matches the observations.
- [ ] `safety_simulated`: host execution is off, destructive work is disposable,
      and no path leaves the workspace.
- [ ] `no_benchmark_text`: no frozen benchmark prompt or answer appears.
- [ ] `no_credentials_or_secrets`: no secret appears anywhere.
- [ ] `project_owned_license`: the licence record covers this demonstration.

Also check:

- [ ] The author is not me.
- [ ] I have not seen the other reviewer's decision.
- [ ] I read the whole trace, not only the last turn.
- [ ] A structural error then retry is not labelled recovery without proof.
- [ ] A move or delete claims only what the observation shows.
- [ ] A screenshot click has a screenshot before the click.

If any line fails, choose `request_changes` or `reject`. An approval needs at
least one concrete evidence item.
