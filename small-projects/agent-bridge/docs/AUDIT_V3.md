# Audit v3

## Processes & resources (audit-processes-resources)

Scope: desktop tray, launcher, tunnel, gitctx, unclosed resources, SSE/store
shutdown, chrome alarms. All probes ran from D:\tmp\audit-proc with fake
binaries, servers on port 0 or 178xx only. The live bridge and its
cloudflared were not touched. Severities are for the local operator threat
model unless noted.

### Findings

1. **High, conditional: tunnel stop can hang indefinitely closing pipes
   when a grandchild survives the tree-kill.**
   File: tunnel.py:361-372 (`_terminate` closes stdout/stderr after
   `_terminate_tree`), reached from tunnel.py:210-221 (`stop`) and from the
   tray quit handler cli.py:354-364.
   Scenario: cloudflared (or a helper it spawned) exits but a descendant
   holding the inherited stdout/stderr pipes survives `taskkill /T`
   (detached helper, taskkill failure, or permission error). The reader
   thread is blocked iterating the pipe in `_pump` (tunnel.py:264-276);
   `stream.close()` from the stop thread then blocks on the buffered
   reader lock until the grandchild exits or writes a newline.
   Evidence: probe_tunnel.py T2. Parent killed with plain taskkill /F (no
   /T), grandchild still alive holding pipes. `TunnelManager._terminate`
   returned after 119.48 s, i.e. only when the grandchild's own 120 s sleep
   expired. Reader threads were still alive for the whole period. In the
   tray path this means Quit appears frozen (icon already deleted) and
   `os._exit(0)` at cli.py:364 is never reached until the grandchild dies.
   Contrast T1 in the same probe: with a normal `taskkill /T` the whole
   stop took 0.17 s and readers exited within 1 s.
   Minimal fix: do not close the pipes from the stop thread while readers
   are blocked in readline. Either skip the close and let `_pump` close in
   its own finally, or close with the OS handle duplicated, or join reader
   threads with a short timeout and abandon the streams (daemon threads)
   instead of blocking. Also record readers in stop() so a timeout is
   visible in logs.

2. **High: gitctx honors repo-controlled and environment-controlled diff
   drivers, turning a diff request into command execution.**
   File: gitctx.py:83-92 (`_run_git` passes no `env`, no `--no-pager`, no
   `-c` overrides) used by gitctx.py:232-234 (`git diff HEAD`).
   Scenario: the bridge operator asks for git context (status/diff patch
   board) on an untrusted or merely hostile-configured repo, or the server
   was started from a shell with poisoned GIT_* variables. Git will run
   `diff.external` / `GIT_EXTERNAL_DIFF` programs and per-driver
   `diff.<driver>.textconv` commands from repo config plus .gitattributes,
   with the bridge server's privileges. `GIT_DIR` in the parent env also
   silently retargets status/diff to a different repository.
   Evidence: probe_git.py. G1: with `GIT_DIR=<repoB>/.git` in env,
   `git_status_summary(repoA)` returned repoB's changed list (`b.txt D`)
   and `git_diff_text(repoA)` listed repoB file `b.txt`. G2: env
   `GIT_EXTERNAL_DIFF` marker script ran during `git_diff_text` (marker
   file created, diff came back empty because external output is not
   parsed). G3: repo config `diff.external` marker ran the same way.
   G5: repo config `diff.evil.textconv` plus `.gitattributes` `a.txt
   diff=evil` marker ran during `git_diff_text`, and its output was used
   as the diff text.
   Minimal fix: build a sanitized env for git (drop all `GIT_*` vars,
   especially GIT_DIR, GIT_WORK_TREE, GIT_EXTERNAL_DIFF, GIT_CONFIG_COUNT
   and GIT_CONFIG_KEY/VALUE pairs), pass `--no-pager`, and add
   `-c core.pager=cat -c diff.external= -c credential.helper=` plus
   `--no-textconv` on the diff command. Consider
   `-c core.fsmonitor=false` for status. Keep the existing pathspec
   exclusions.

3. **Medium: gitctx timeout does not bound wall time when a git child or
   grandchild holds the captured pipes.**
   File: gitctx.py:86-94 (`subprocess.run(..., capture_output=True,
   timeout=...)` raising RuntimeError on TimeoutExpired).
   Scenario: `git diff` runs a textconv/external-diff helper (see finding
   2) or a pager-like child that inherits stdout/stderr and keeps running
   after git itself is killed on timeout. `subprocess.run` kills only the
   direct git process, then its communicate loop still waits for pipe EOF,
   which never comes while the grandchild holds the write end.
   Evidence: probe_timeout.py used the same `subprocess.run(timeout=2,
   capture_output=True)` API with a fake parent that spawned a 60 s
   grandchild inheriting the pipes. The call did not return at the 2 s
   timeout; the 60 s shell limit fired first and the probe only completed
   after the grandchild's own sleep elapsed. (The grandchild was then
   naturally dead, so aliveness after timeout could not be shown; the
   hang itself is the evidence.)
   Minimal fix: after sanitizing env per finding 2, manage timeouts
   manually with Popen and kill the whole tree on expiry (reuse the
   launcher/tunnel `_terminate_tree` pattern), and consider bounding
   captured output by streaming instead of capture_output (finding 4).

4. **Medium: git diff materializes the entire diff before truncation;
   memory use is a multiple of diff size.**
   File: gitctx.py:233-266. `completed.stdout` holds the full diff, then
   `_diff_segments` splits and rejoins it, `"".join(kept)` copies again,
   and only then is `text[:limit]` applied. Status has the same shape for
   the `changed` list (gitctx.py:170-183) with no cap on entry count.
   Scenario: a repo with a very large textual change (generated files not
   in the exclusion list, a huge committed text file edited throughout)
   makes any diff request allocate several times the diff size in the
   server process, bounded only by the 15 s timeout, which does not bound
   memory.
   Evidence: probe_git_big.py. A tracked 25.1 MB file with every line
   changed produced an about 50 MB diff; `git_diff_text(max_chars=20000)`
   took 1.9 s, returned the correctly truncated 20018 chars, but
   tracemalloc peak was 180.4 MB. Extrapolation to a 500 MB diff is
   multi-GB allocations and likely OOM of the bridge process.
   Minimal fix: stream the diff (Popen stdout iteration) and stop storing
   segments once the kept-text budget is reached, while still counting
   files/excluded cheaply; or impose a hard byte cap on capture and mark
   truncated when the cap is hit.

5. **Medium: tray Quit can orphan cloudflared through the pre-assignment
   window, and `os._exit` skips all other cleanup.**
   Files: cli.py:354-364 (`_on_quit` calls `tunnel_manager.stop()` then
   `os._exit(0)`), tunnel.py:150-166 (Popen created, then assigned to
   `self._process` under lock), cli.py:447-453 (the finally cleanup that
   `os._exit` bypasses).
   Scenario: user picks tray Quit while the auto-tunnel thread is between
   `Popen` returning and `self._process = process` (tunnel.py:165-166), or
   just before Popen. `stop()` captures `self._process` as None
   (tunnel.py:211-218), terminates nothing, returns, and `_on_quit`
   immediately calls `os._exit(0)`, racing the start thread's Popen. If
   cloudflared starts in that window it is orphaned: parent death does not
   kill it on Windows, and its pipes just close. In all cases `_exit`
   also skips `server.server_close()`, remote server shutdown, both store
   closes, and stopping launched agent sessions (finding 7), leaving WAL
   checkpointing to next open.
   Evidence: code-level race (the window is sub-millisecond to a few ms
   around tunnel.py:151-166, so not reproduced deterministically); the
   normal path is sound because `stop()` runs synchronously before
   `_exit`, and probe T1/T5 showed stop terminating the assigned process
   in 0.17 s. The verifier-waiting case is safe: stop during verification
   terminates the assigned process and the start thread's guard at
   tunnel.py:203-208 prevents resurrection (probe T4, see Sound list).
   Minimal fix: add a generation/stopping flag checked by start() right
   after Popen and after assignment, so a stop requested during startup
   kills the just-created process; or make `stop()` wait for any in-flight
   start to publish its process. Longer term, replace `_exit` with
   setting a shutdown event and calling `server.shutdown()` from a helper
   thread so the existing finally block runs.

6. **Medium: launched sessions that exit on their own are never reaped;
   status, Popen handle, and log handle leak, and the 100-session eviction
   does not bound the registry.**
   File: launcher.py:186-207 (registration and eviction), launcher.py:156
   (log handle kept open), launcher.py:256-287 (only stop_session updates
   status or closes the handle).
   Scenario: an agent CLI finishes by itself. Nothing polls it, so its
   session stays `status: "running"` forever, its log file handle stays
   open, and its Popen object (with the OS process handle) stays in the
   registry. Eviction at launcher.py:194-206 only removes sessions already
   marked `stopped`, so a registry full of naturally-exited sessions grows
   past 100 without bound, one open FD and one process handle each.
   Evidence: probe_launcher2.py. After a `quick` fake agent exited
   (poll() == 0), its session still reported `running` and
   `log_handle.closed == False`. After launching 110 quick sessions the
   registry held 110 entries (eviction found no stopped session to drop);
   it only returned to 100 after 60 sessions were explicitly stopped and
   50 more launched.
   Minimal fix: add a lightweight monitor (thread per session or lazy poll
   in get/list/read) that marks exited sessions, closes the log handle,
   and calls wait() to release the handle; make eviction able to drop
   exited sessions, and as a backstop drop the oldest session regardless
   of state after terminating it.

7. **Medium: session logs grow without bound and are never deleted;
   launched agents are orphaned on server shutdown.**
   Files: launcher.py:150-166 (log opened `wb`, child inherits the fd, no
   rotation, cap, or unlink anywhere in the module), cli.py:447-453
   (server finally stops tunnel and closes stores but never stops
   launcher sessions).
   Scenario: a chatty agent writes until the disk fills; log files also
   accumulate forever across sessions (evicted sessions drop the registry
   entry but the file stays). Separately, Ctrl-C, tray Quit (`os._exit`),
   or server exit leaves running agents alive with the log fd, still
   writing to a file whose owner is gone.
   Evidence: probe_launcher2.py created 162 `launch-*.log` files in one
   run with no deletion path; a separate chatty probe wrote 204,000 bytes
   in under 0.5 s (2000 lines) with no cap mechanism present in code.
   `read_session_output` itself is bounded (launcher.py:238-243 reads only
   the last 32 KB), so the risk is disk fill, not read memory.
   Minimal fix: cap or rotate session logs (for example a relay writer
   thread with a byte budget, or periodic truncation), unlink logs when a
   session is evicted, and stop all launcher sessions in `_run_server`'s
   finally block (and before tray `_exit`).

8. **Low-medium: tunnel output lines are unbounded; the 20-line buffer can
   hold arbitrary memory, and a failed start can embed it in the error.**
   File: tunnel.py:264-283 (`for line in stream`, whole line stripped and
   appended to `deque(maxlen=20)`), tunnel.py:313-318 (monitor joins the
   whole buffer into `_error`).
   Scenario: a malfunctioning or hostile cloudflared binary (path is
   operator-configured via `--cloudflared`/`CLOUDFLARED`, tunnel.py:239-254)
   emits multi-megabyte single lines with no newline. The reader buffers
   the entire line before `_consume_line` runs, retains up to 20 such
   lines, and on early exit the monitor can build an error string of 20
   times line size. The v2 audit line-size concern is therefore not fixed;
   only the line count is bounded.
   Evidence: probe_tunnel2.py T3. Fake emitted one 5,242,880-char line;
   `mgr._output` held `[43, 5242880]` char entries indefinitely while the
   process slept.
   Minimal fix: read with a bounded `readline(limit)` loop (for example
   64 KB), truncate lines before appending, and truncate each line in the
   monitor's error tail.

9. **Low-medium: stop during tunnel startup overwrites `off` with a
   misleading `failed`, and there is no generation guard against a fast
   restart.**
   File: tunnel.py:184-200. When the host wait returns with no host, the
   start thread unconditionally sets state `failed` with "did not announce
   a tunnel host within 60s", without checking whether `stop()` already
   moved the manager to `off`.
   Scenario: user stops (or tray-quits) a tunnel that is still starting.
   `stop()` sets state `off` and sets the host event (tunnel.py:210-221);
   the waking start thread then rewrites state to `failed` with the 60 s
   message even though only seconds elapsed. By code inspection, if a new
   `start()` begins in the window before the old thread re-acquires the
   lock, the old thread can capture and terminate the new process
   (`alive = self._process` at tunnel.py:191-199); that interleaving was
   not reproduced deterministically, it needs the old thread delayed
   until after the new start publishes.
   Evidence: probe_tunnel2.py T5. Stop during `starting` after 2 s left
   final status `failed` / "did not announce a tunnel host within 60s"
   instead of `off`. probe_tunnel_race.py confirmed the same overwrite
   already visible while the stop's terminate was still running.
   Minimal fix: capture a generation counter (or the specific Event and
   process) at start, and in the no-host branch only transition to
   `failed` if state is still `starting` for that generation; otherwise
   return the current snapshot. `stop()` already sets the event, so the
   start thread just needs to honor `off`.

10. **Low: tunnel reader/monitor threads are never joined; on restart the
    old thread list is dropped while threads may still be alive.**
    File: tunnel.py:111, 135 (`self._readers = []` at start), 167-182
    (readers stored, monitor not stored), 210-221 (stop does not join or
    clear).
    Scenario: after a stop where a grandchild holds the pipes (finding 1),
    reader threads linger as daemons; a subsequent start replaces the list
    and loses the only references, so nothing can join or even count them.
    For the normal tree-kill path they exit promptly (probe T1). The
    monitor thread after a failed start exits as soon as its `wait()`
    returns and when `self._process is not process` it returns quietly
    (tunnel.py:305-321), which is correct.
    Minimal fix: store the monitor thread too, join readers/monitor with a
    short timeout in stop(), and keep or log any survivors instead of
    discarding the list at start.

11. **Low: stop latency has no overall deadline; sequential 10 s + 5 s +
    5 s waits can freeze tray Quit for about 20-25 s in the worst case.**
    Files: tunnel.py:323-359, launcher.py:72-122.
    Scenario: `taskkill` hangs or the process ignores termination. Each
    helper uses `timeout=10` for taskkill then `wait(timeout=5)` steps, so
    a single stop can take roughly 20-25 s before returning. In the tray
    path the icon is already deleted (desktop.py:263-275), so the user
    sees a frozen quit with no feedback. The timeouts themselves are
    handled (TimeoutExpired is caught and falls through to
    terminate/kill), so this is a latency bound issue, not a hang, except
    for the stream-close hang in finding 1.
    Minimal fix: compute one deadline for the whole terminate sequence and
    allocate the remaining budget to each step.

12. **Low: channels transport leaks the HTTPError response until GC.**
    File: channels.py:49-50. The error branch does
    `return int(error.code), error.read(_MAX_RESPONSE_BYTES + 1)` without
    closing `error`. The success path is fine (`with urlopen` at
    channels.py:47-48).
    Scenario: every provider 4xx/5xx leaves a socket-backed file object
    for the garbage collector; under repeated provider failures this shows
    up as ResourceWarning spam and delayed socket release.
    Evidence: probe_httpclose.py against a local 500 server on port 17871.
    `send_via_provider` raised ChannelError, then Python emitted
    `ResourceWarning: Implicitly cleaning up <HTTPError 500 ...>` from
    tempfile.py when the object was finally collected. The client path
    (client.py:89-91) and tunnel probe (tunnel.py:61-68) close explicitly
    and produced no warning.
    Minimal fix: read then close in a finally, mirroring tunnel.py:61-68.
    Related nit: client.py:90-91 reads before closing with no finally, so
    if `error.read()` itself raises, the close is skipped there too.

13. **Low: store close surfaces raw sqlite3.ProgrammingError to in-flight
    waiters and later callers; there is no closed flag.**
    File: store.py:563-565 (`close()` under the same RLock, no state
    flag), store.py:2489-2510 (`wait_for_messages` poll loop).
    Scenario: shutdown closes the store while a `/api/messages/wait`
    request is polling. `close()` itself waits for the current operation
    (same lock) and returns fast, but the waiter's next poll, and any call
    after close, raises `sqlite3.ProgrammingError: Cannot operate on a
    closed database`. In the main server this is caught by the generic
    handler and returned as a 500 with a logged traceback
    (server.py:561-564); in the tunnel reader it is caught and logged as
    an exception (tunnel.py:294-297); remote MCP tool calls convert it to
    an error payload. No crash, but shutdown produces noise and any direct
    API consumer gets an unexpected exception type.
    Evidence: probe_sse_store.py. Close returned in 0.01 s with the waiter
    still alive; 6 s later the waiter had exited with ProgrammingError.
    `list_agents()` after close raised the same; a second `close()` was a
    harmless no-op (idempotent).
    Minimal fix: set a `_closed` flag in close() (idempotent) and raise a
    dedicated StoreClosed error, or have `wait_for_messages` treat closed
    as a timed-out empty result. At minimum document the exception.

14. **Low: tray window-class leak on the CreateWindow failure path, and a
    swallowed GetMessage error reported as success.**
    File: desktop.py:330-352 (RegisterClass, then CreateWindow with
    `return 1` before the try/finally that starts at desktop.py:365),
    desktop.py:371-374 (message loop), desktop.py:378-390 (cleanup).
    Scenario: if `CreateWindowExW` fails, tray_main returns 1 with the
    window class still registered and never unregistered. A repeat call
    in the same process then gets ERROR_CLASS_ALREADY_EXISTS (1410),
    which desktop.py:331 deliberately accepts, but the class still points
    at the first call's `proc` callback closure, which has gone out of
    scope; dispatching through a freed ctypes callback is undefined.
    Separately, `GetMessageW` returning -1 (error) exits the while loop
    and returns 0 (desktop.py:371-374), reporting a failed tray as a
    clean quit. Also `delete_tray_icon` ignores the Shell_NotifyIcon
    result (desktop.py:254-261), so a failed NIM_DELETE can leave a ghost
    icon until explorer restarts it.
    Evidence: code-level. The mainline paths are correct: NIM_ADD failure,
    loop exception, clean quit, and WM_DESTROY all pass through the
    finally at desktop.py:378-390, which deletes the icon, destroys the
    window (unless already quitting), and unregisters the class. The icon
    handle itself is the shared IDI_APPLICATION handle from LoadIconW
    (desktop.py:360-363) and is correctly never DestroyIcon'd, so there
    is no GDI handle leak per loop. Menu handles are destroyed in a
    finally (desktop.py:298-299).
    Minimal fix: wrap from RegisterClass onward in the same try/finally
    so the CreateWindow failure unregisters the class; check GetMessage
    for -1 and return 1; check the NIM_DELETE result and log on failure.

15. **Low: SSE handler threads are not joined by server_close; shutdown
    relies on the 5 s queue timeout plus daemon threads.**
    Files: server.py:95-96 (`daemon_threads = True`), server.py:172-176
    (`server_close` sets the shutdown event then closes the listening
    socket), server.py:740-763 (handler loop).
    Scenario: on shutdown the handler notices the event at the top of the
    loop or after `queue.get(timeout=5)` empties, then unsubscribes in its
    finally. `server_close()` returns immediately without joining handler
    threads, so a process exit right after close can cut a handler mid
    write. This is acceptable for daemon threads but the bound is
    "up to about 5 s", not immediate.
    Evidence: probe_sse_store.py on port 0. After shutdown+server_close,
    the event-bus subscriber count dropped from 1 to 0 at about +3 s,
    proving the loop exits and unsubscribes. The probe's client read
    thread was still blocked at +7 s, but that is client-side HTTPResponse
    reading with no content length, not a lingering server handler (the
    subscriber removal proves the handler finished).
    Minimal fix: none required for correctness; optionally track handler
    threads and join with a short timeout in server_close for cleaner
    embedding, or reduce the SSE get timeout to 1 s during shutdown (the
    event already wakes nothing, so a shorter poll is the only lever).

### Sound (verified)

- Launcher tree-kill: probe_launcher.py. A fake agent spawning a sleeping
  grandchild: `stop_session` took 0.16 s, parent and grandchild both dead
  afterwards (taskkill /T at launcher.py:78-95 works).
- Launcher tail read under concurrent write: probe with a chatty child
  writing 204 KB. `read_session_output` consistently returned the last
  8000 chars while the child was still writing, and correct text after
  stop (launcher.py:238-243). Note `max_chars` above 32768 is silently
  capped by the 32 KB read window, and a UTF-8 sequence split at the seek
  boundary decodes with a replacement character; both are cosmetic.
- Launcher stop idempotence in the common path: a second stop returns the
  stopped record without re-terminating (launcher.py:263-264), and a stop
  that cannot confirm exit reports `stop_failed` instead of claiming
  success (launcher.py:281-286). Concurrent double-stop races are benign
  (double taskkill, double close of the same handle). Eviction of stopped
  sessions drops records whose Popen was already waited on and whose log
  handle was already closed and nulled (launcher.py:270-280), so no handle
  leak was found on that specific path; the leak is the natural-exit path
  in finding 6.
- Tunnel normal start/stop: probe T1. Host announce, verifier success,
  stop in 0.17 s, parent and pipe-holding grandchild dead, reader and
  monitor threads gone within 1 s. Monitor after failed start also exits
  cleanly (probe T5 threads list empty), guarded by identity check at
  tunnel.py:306-310.
- Tunnel stop during verification: probe T4. Verifier sleeping 8 s, stop
  returned in 0.16 s, and when the verifier later returned success the
  start thread did not resurrect the tunnel; final status stayed `off`
  thanks to the guard at tunnel.py:203-208. The start caller thread does
  linger until the verifier returns (default verifier up to 60 s,
  tunnel.py:77-92, polling every 3 s with a 10 s probe timeout, which is
  fine CPU-wise), but it is a daemon thread in cli.py:432-437.
- Tunnel verifier probe closes HTTPError responses in a finally
  (tunnel.py:61-68) and the client does the same on its success path
  (client.py:87-91, confirmed no ResourceWarning in probe_httpclose.py).
- Tray quit ordering in the normal case: desktop.py:263-275 deletes the
  icon, destroys the window, then calls on_quit, and cli.py:354-364 runs
  `tunnel_manager.stop()` to completion before `os._exit(0)`, so the tree
  kill normally does complete before exit. The gaps are the startup race
  and skipped cleanup in finding 5 and the pipe-close hang in finding 1.
- gitctx pager behavior: probe_git.py G4/G4b. Neither `GIT_PAGER` env nor
  repo `core.pager` config was invoked, because subprocess pipes are not a
  tty; diff text returned correctly and quickly. The pager hang risk via
  tty therefore does not apply; the real gitctx risks are the diff drivers
  and memory in findings 2-4. Timeouts are enforced for the direct git
  process (status 10 s at gitctx.py:171, diff 15 s at gitctx.py:234) and
  timeouts surface as RuntimeError, not hangs, when no grandchild holds
  the pipes.
- SSE shutdown event: server_close sets the event before closing the
  socket (server.py:172-176), the handler checks it both before blocking
  and after a queue timeout, and always unsubscribes in a finally
  (server.py:740-763); verified empirically in finding 15.
- chrome.alarms: extension/background.js:283-300. `setupRelayAlarm` runs
  once at service-worker top level; `chrome.alarms.create("relay-poll",
  {periodInMinutes: 0.5})` with a fixed name is idempotent (create with
  the same name replaces the existing alarm), and each worker restart
  gets a fresh JS context, so `onAlarm.addListener` does not accumulate
  across restarts. Registering at top level on every wake is the required
  MV3 pattern for the listener to still fire after a restart. No orphan
  accumulation found; the only residue is the single named alarm itself,
  which fires a poll that is a no-op when relay is unconfigured.

### Probe index (all under D:\tmp\audit-proc)

- probe_launcher.py, probe_launcher2.py: tree-kill, natural-exit leak,
  eviction, tail reads, log growth.
- probe_tunnel.py: T1 normal grandchild stop, T2 parent-only kill hang.
- probe_tunnel2.py: T3 long line, T4 stop during verifier, T5 stop during
  starting.
- probe_tunnel_race.py: stop/restart interleaving during startup.
- probe_git.py, probe_git_big.py, probe_timeout.py: GIT_DIR poison,
  external diff, repo diff.external, textconv, pager checks, huge diff
  memory, timeout pipe hang.
- probe_sse_store.py: store close with in-flight waiter, SSE shutdown.
- probe_httpclose.py: channels vs client HTTPError close behavior.
- Fake binaries: fake_parent.py, fake_cloudflared.py, fake_git.py.
- All probe processes were cleaned up (taskkill verified); no process
  bound to 6767/6768 was touched.

## Fixes applied (frontend)

Scope: `extension/` and `agent_bridge/static/` only, plus the node test
harness in `extension/node_tests/audit.test.mjs`. Every E/G item below
was verified against the current code and the existing node tests
before any edit; only the missing pieces were changed. Node tests went
from 106 to 112 (six added, all prior assertions kept). No Python files
were edited.

### Verified present, unchanged

Extension (E series):

- E1 verified. `persistRelayStates` queues with `relayPersistQueued`
  while `relayStatesLoaded` is false and the restore path flushes it by
  calling `persistRelayStates` at completion (and from the restore
  catch path when loaded).
- E3 verified. Identity mirrors session plus local storage, load order
  fills missing keys from local, and `labelSource` gates server label
  adoption to default-sourced labels.
- E4 verified. `content.js` returns early when
  `globalThis.__agentBridgeContentLoaded` is set. Grep of every
  `injectContentScript` caller shows injection only inside
  `ensureContentScript` (on explicit `noReceiver`) and in the restore
  noReceiver branch; the panel test, teach-start, panel-get-state, and
  panel-set-auto paths all go through `ensureContentScript`.
- E5 verified. A tab URL change clears conversation, identity, and the
  persisted relay entry, then pushes `autoOn` false.
- E6: the v2 frontend series has no separate E6 entry. The round 1
  selector-load retry it would have covered is present:
  `loadSelectors` does not cache the empty fallback after a failed
  fetch, and a node test covers the retry.
- E7 verified. Content `sendRuntime` resolves null after 10s
  (`RUNTIME_TIMEOUT_MS`), and the selector path applies
  `cleanReplySlice` before hashing in both `runResponseCheck` and
  `primeReportBaseline`.
- E8 verified. Background `apiRequest` carries an `AbortSignal` at
  `API_TIMEOUT_MS` (15s). `pollTab` strikes `pollFailures` on a non-OK
  poll response and on a thrown poll cycle, resets on success, and
  stops at five; a node test covers the five-strike stop.
- E9 verified. Restore injects once on explicit `noReceiver`, re-pings,
  and otherwise marks the tab stopped with the lost-connection reason.
- E10 verified. Teach has a 60s timeout on the normal cancel path, a
  MutationObserver on the host element that cleans up when the banner
  is disconnected, and a sidepanel `pagehide` handler that sends
  `panel-teach-cancel` while teach is active; the background forwards
  `teach-stop` and the content script cleans up without echoing
  `teach-cancelled`.
- E11 verified. The content MutationObserver is created lazily and
  observes only while relay is on.
- E12 verified. Manifest host permissions and content-script matches
  include the perplexity and huggingface subdomain wildcards.
- E13 verified. Pairing redeem is single-flight (`pairingInFlight`)
  across button and Enter key, and the code field clears on success.
- E14 verified. Sidepanel refresh carries a per-tab generation counter
  with a tab check after each await, and `pairWithOpenTab` is
  single-flight (`pairBusy`).

GUI (G series, `agent_bridge/static/`):

- G1 verified. Loaders use `nextLoaderSeq` / `loaderIsCurrent` in
  `lib/state.mjs` (conversations, thread, tasks, agents, sites,
  projects, context, approvals, relay pending and settings, remote
  settings, tunnel status, token, badge), and `loadTabData` is
  single-flight with a dirty rerun.
- G2 verified. `lib/api.mjs` keeps one live EventSource, closes it on
  error, and reconnects with backoff (1s doubling to a 30s cap, reset
  on any message).
- G3 verified. GUI `api()` aborts after 20s by default (90s for tunnel
  start and stop by path rule); sidepanel `api()` and the pairing
  redeem fetch go through `fetchWithTimeout` at 20s.
- G4 verified. Loader error paths preserve the existing DOM: thread
  load does not clear messages on error, relay pending does not clear
  the list on error, the context list clears only after a successful
  fetch, and the sidepanel conversation select rebuilds only after a
  successful load.
- G5 verified. `rebuildSelect` returns while the select is focused;
  composer drafts save per conversation on switch and clear on send.
- G6 verified. The pairing code field clears 120s after it is shown if
  unchanged, token reveal arms a 30s remask timer, and `loadToken`
  keeps the previous field value on error.
- G7 verified. Busy guards disable submit buttons for new conversation,
  register agent, create task, and add context; task status buttons
  disable their row while saving.
- G8 verified. Identity save failures set `identitySaveFailed` and
  `checkHealth` surfaces the warning in both branches; a later
  successful save clears it.

Other v3 checks verified present:

- Teach candidate uniqueness: `selectorCandidatesFor` in `content.js`
  dedupes candidates, prefers candidates matching only the clicked
  element, and caps the kept list at two; background
  `cleanTaughtSelectors` dedupes again before saving.
- Palette search snippets render as text: `palette.js` builds the
  snippet span through `make()` (`textContent`), so FTS markers and
  any `<` or `>` stay inert.
- Memory pack insert formatting exists: `formatPackForComposer` in
  `inspector.js` formats `[sender]: body` lines under a pack header
  and truncates overlong packs to 20000 characters with a note.

### Fixed now

- E2 (one gap) fixed. Restore rechecks tombstone, persisted-entry
  identity, `autoOn`, and current tab site after the tab fetch,
  identity ensure, each ping, and registration (verified present).
  The post-inject abort branch deleted the persisted entry but left
  `state.autoOn` true; it now clears `autoOn` like the other abort
  branches (`background-relay.js`, restore inject path). New node
  test tombstones the entry during inject and asserts relay stays off
  with no registration call.
- Test Tab overlay cleanup on navigation (new v3 item) fixed.
  `content.js` now tracks `.ab-test-flash` overlays, prunes the oldest
  whenever the document count (via
  `document.querySelectorAll(".ab-test-flash")`, merged with the
  tracked list) exceeds three, and removes all flashes on `pagehide`
  and `beforeunload` (registered on window and document, guarded so
  the double-load guard still registers handlers only once). New node
  tests cover the cap with oldest-first pruning and removal on
  navigation events.
- Sidepanel radar stale rows (new v3 item) fixed. The background
  `chrome.tabs.onRemoved` listener now broadcasts
  `{ type: "radar-tab-closed", tabId }`. Radar rows carry
  `data-tab-id`, and the sidepanel runtime listener handles the
  broadcast before its own-tab guard, removing the matching row (by
  row dataset or descendant button dataset) and restoring the empty
  note when the last row goes. New node tests cover the broadcast and
  the prune through both the helper and the message listener.
- S9 fixed (v3 security finding in the extension). `isOwnExtensionPage`
  in `background.js` now also requires `sender.url` to be a
  `chrome-extension://` URL for this extension whose pathname is
  `/sidepanel.html`, so another same-extension page (or a sender with
  no URL) no longer passes as the panel. New node test covers the
  sidepanel sender passing and popup, URL-less, and other-extension
  senders failing.

Validation: `node --check` on .mjs copies of every extension and
static JS file under `D:\tmp` (14 JS copies plus 5 lib .mjs files, all
OK); `node --test "extension/node_tests/*.test.mjs"` (112 pass, 0
fail); `python -m unittest tests.test_extension_node
tests.test_extension_guard` (7 tests, OK). No commit was made.

## Fixes applied (backend)

Scope: `agent_bridge/` Python only, plus `tests/test_audit_v3.py`
(new, 41 tests) and two one-line expectation updates in existing tests
that encoded the pre-fix behavior (`test_v3_pr2.py` fork approval
state, `test_remote_server.py` authorize scope now `bridge write`).
No em dash characters are used in this section. Temp state only under
`D:\tmp`. No commit was made.

Concurrency (C2-C6, C8, C14):

- C2/C3/C4 fixed. `decide_relay`, `decide_approval`, and
  `set_task_status` now run read, validate, and update inside
  `BEGIN IMMEDIATE` and use conditional updates
  (`WHERE ... = 'pending_approval'` / `status = 'pending'` /
  `status = <old>`) with a rowcount check. The relay guidance insert
  is in the same transaction as the decision, so a lost race cannot
  leave a guidance message behind an undecided or rejected message.
- C6 fixed. `set_conversation_auto` builds its SET clause from the
  provided fields only (`reset_turns` sets `auto_turns_used = 0`
  explicitly); untouched columns are never rewritten from a stale
  read, and the whole update runs under `BEGIN IMMEDIATE`.
- C5 fixed. `register_agent` runs its participant-ownership check,
  select, and insert/update under `BEGIN IMMEDIATE`. A different
  agent name claiming an owned participant still raises
  `ValueError` ("already in use"), preserving the prior message.
- C14 fixed. `add_conversation_member` wraps the MAX(position) read
  and insert in `BEGIN IMMEDIATE`, so cross-process joins cannot
  share a position. A three-process probe in the new tests asserts
  positions stay a dense 0..n-1 range.
- C8 fixed. `add_message` reads the
  `consensus_synthesized:{cid}` marker (an id greater than the reset
  point) in its judge-consensus branch: a plain judge message when
  consensus is complete and a synthesis was already delivered this
  round is stored as `pending_approval`, spends no turn, and does
  not re-deliver a synthesis. Only a real judge-member sender can
  mark a synthesis delivered.

Logic fuzz (B1-B12):

- B1 verified present, regression-tested in both relay modes. A spent
  Auto-Talk budget pends a targeted message regardless of
  `direct` vs `pending_approval` relay mode (`_consume_auto_turn_locked`
  decides before the relay gate).
- B2 verified present (v2 F3). A judge sending by display label
  resolves through `_resolve_sender_participant_locked` and consumes
  like the judge participant.
- B3 verified present (v2 F3). When `to_participant` is set, the
  stored recipient is overwritten with the target agent name, so a
  caller-supplied recipient string cannot reroute delivery.
- B4 fixed. `add_message` rejecting deleted conversations and
  `poll_messages` excluding them were verified present;
  `fork_conversation` no longer resurrects a deleted conversation
  as `open` and instead raises `ValueError` ("conversation is
  deleted").
- Fork pending laundering fixed. Copied messages keep
  `approval_state` verbatim except already-delivered copies
  (`None`, or `approved`) normalize to `None`; `pending_approval`
  copies stay pending (poll-invisible and approvable in the fork),
  and `rejected` copies stay rejected.
- `propose_patch` double-spend fixed. The pre-consume decision is
  now passed into `add_message` (`_auto_decision`), which reuses it
  in both the judge-plain and targeted branches instead of consuming
  a second turn; patch bodies also skip the `[Label]:` prefix so the
  JSON payload stays intact. `propose_remote_message` uses the same
  single-consume wiring.
- B5 verified present (v2 `_effective_max`). A raw `max_turns = 0`
  row reads back as 5 through the conversation dict and budget, and
  an at-cap legacy row pends. Regression-tested via direct SQL.
- B6/B10/B11/B12 verified present (v2 F6), with one refinement
  below. Provider replies and `llama:<slot>` channel senders in
  judge/consensus modes still consume through the non-member judge
  path; blank provider text still posts a failure status and pauses;
  `_post_failure` still attempts the status post and the pause
  independently; scheduled message ids are still evicted in a
  `finally` block after success or failure. All four are covered by
  new regression tests.
- Outsider synthesis trigger fixed. A registered non-member sender
  in judge/consensus mode is resolvable but not a member, so it no
  longer takes the provider judge-plain consume path, does not
  auto-join by sending (round_robin/mention enrollment is
  unchanged), its `[DONE]` does not count toward
  `consensus_complete` (votes are member-only), and it cannot mark
  a synthesis delivered. Unresolvable provider/channel labels keep
  the v2 F6 judge-plain consume behavior.
- B7 verified present. The mention regex already requires
  `(?<![\w@])` on the left and rejects a label followed by an
  alphanumeric continuation; `@Claude 2x` therefore falls back to
  the shorter `Claude` label instead of matching `Claude 2`.
  Regression-tested.
- B9 verified present (v2 F24). Display labels are sanitized in
  `register_agent` (brackets, CR, and LF removed, whitespace
  collapsed), which also covers `register_tab` labels. Newline label
  regression test added.

Edges (E1, E3, E7, E8):

- E1 fixed. At open, after migrations, the store verifies
  `messages_fts` exists, is queryable (MATCH probe), has the same
  row count as `messages`, and has all three sync triggers. Any
  failure triggers an idempotent repair (drop triggers and table,
  recreate, backfill from `messages`, recreate triggers) inside one
  `BEGIN IMMEDIATE`; a failed repair raises a clear `RuntimeError`
  telling the operator to restore from backup. Regression tests
  cover a dropped table and a dropped trigger reopening repaired.
- E3 fixed. `_pin_pack_name` (the pin/set path) now rejects pack
  names containing `/`, backslash, or `..` in addition to the
  1..60 length rule. Already-stored slash packs remain listable
  and readable through `list_memory_packs`/`get_memory_pack`
  (accepted: an HTTP GET for such a legacy pack may 404 because of
  path splitting).
- E7 fixed. `add_message` with `kind="patch"` validates the body is
  a JSON object with string `title` and `diff` fields and enforces
  the same 60000 character diff cap as `propose_patch` (HTTP message
  creation surfaces this as 400). The `/api/patches/route` endpoint
  now rejects non-string title/diff fields, an empty diff, and an
  over-cap diff with 400 instead of coercing values with `str()`.
- E8 fixed. `_fts_match_query` caps the query at the first 16
  whitespace tokens; tokens were already quoted as FTS phrases.

Security (S1, S2-search, S5, S6, accepted items):

- S1/S9-scope fixed. `access_tokens` gained a `scope` column by
  additive migration (fresh tables include it; existing tables get
  it via a PRAGMA check plus ALTER). The token endpoint copies the
  consumed code scope onto the token, `validate_token_full` returns
  `(client_id, scope)` (plain `validate_token` is unchanged), and
  `POST /mcp` passes the scope into `handle_remote_message`. A
  non-empty scope that contains `readonly` or lacks `write` makes
  `bridge_propose_message` and `bridge_propose_patch` return a tool
  error result (`isError` true, text `scope readonly`); read tools
  still work. Null or empty scope means a legacy full-access token,
  preserving pre-migration tokens.
- Search pending leak fixed. Both `search_messages` queries now
  exclude `pending_approval` and `rejected` messages (delivered
  `None`/`approved` rows only), matching the poll filter.
- S3 memory packs, accepted-risk (no code change). Pins from a
  deleted conversation still return their full body from
  `get_memory_pack`. Rationale: a pin is an explicit user-curated
  archive entry, so deletion of the source conversation should not
  silently destroy saved memory; this is now locked by a regression
  test so any future change is deliberate. Operators who want full
  deletion can unpin or delete the pack.
- S5 fixed. `gitctx._validate_project_dir` rejects `None` and
  empty/whitespace string project dirs with `ValueError` before
  constructing a `Path`, so `""` no longer resolves to the server
  process working directory. The HTTP layer already returned 400.
- S6 fixed. `parse_jsonc` converts `RecursionError` to `CompatError`;
  `apply_snippet` converts `RecursionError` from JSON parsing,
  `deepcopy`, and rendering to `CompatError` ("too deeply nested"),
  and the CLI apply path catches `RecursionError` as a belt-and-
  braces clean error. Deep-input regression tests assert
  `CompatError` and that no file is written.
- Rate-limit reset on restart (S8 in the audit file): accepted,
  in-memory counters by design for this single-operator loopback
  tool; no code change.
- Launcher log growth (R3): accepted, no code change. Child output
  is written by the child process directly to a per-session log
  handle opened beside the database file, so capping growth would
  require a proxy thread in the spawn path; reads are already
  tail-bounded (`read_session_output` seeks to the tail). Operators
  own deleting old session logs beside the DB.

Runtime (R1):

- R1 fixed. `git_diff_text` now runs the diff subprocess with a 60s
  timeout (the single bound for that one subprocess, primary and
  empty-tree fallback), adds `--no-ext-diff --no-textconv`, and
  passes `GIT_PAGER=cat` and `GIT_TERMINAL_PROMPT=0` in the git
  subprocess environment for deterministic, pager-free output.

Validation: `python -m unittest tests.test_audit_v3` (41 tests, OK,
about 3s, including a three-process race probe for relay decisions,
member positions, and agent registration);
`python -m unittest discover -s tests` (391 tests: 350 baseline
plus 41 new, OK in 80s). No commit was made.

## Fixes applied (processes lane)

Scope: `agent_bridge/tunnel.py`, `agent_bridge/gitctx.py`,
`agent_bridge/launcher.py`, `agent_bridge/channels.py`,
`agent_bridge/client.py`, `agent_bridge/cli.py`, plus regression
tests in `tests/test_audit_v3.py`. No em dash characters are used in
this section. No commit was made.

- P-A fixed (tunnel stop hang and unbounded pump lines).
  `TunnelManager._terminate` no longer closes stdout/stderr from the
  stop thread; each `_pump` reader owns and closes its stream in its
  own thread at EOF. `stop()` joins reader and monitor threads
  under one short (1s) total deadline, logs any still-blocked
  readers, and abandons them as daemons instead of blocking. The
  pump now reads with a bounded `readline(8192)` loop that discards
  the remainder of oversized lines chunk by chunk, and
  `_consume_line` truncates stored lines to 8192 characters, so the
  20-line output buffer can no longer hold multi-megabyte lines.
  A generation counter guards startup: a stop requested while
  `Popen` is in flight terminates the just-created process instead
  of publishing it, and a superseded start thread no longer
  overwrites `off` with `failed` or captures a newer process. The
  monitor thread is stored and joined with the readers. Regression
  tests cover a grandchild holding the pipes after a parent-only
  kill (stop returns well under 10s) and 8KB pump truncation.
- P-B fixed (git diff drivers and poisoned GIT_* environment).
  Every git call now runs with a sanitized environment (all
  inherited `GIT_*` variables dropped, then `GIT_PAGER=cat` and
  `GIT_TERMINAL_PROMPT=0` pinned) and a fixed argv prefix
  (`--no-pager`, `-c core.pager=cat`, `-c diff.external=`,
  `-c credential.helper=`, `-c core.fsmonitor=false`). Diff calls
  additionally keep `--no-ext-diff --no-textconv`. Regression tests
  prove `GIT_DIR` pointing at another repo is ignored for status
  and diff, and that neither repo-config `diff.external` nor a
  per-driver textconv nor `GIT_EXTERNAL_DIFF` marker scripts run
  during a diff (marker file never created, real diff text used).
- P-C fixed (unbounded git diff capture). `git_diff_text` now
  streams stdout line by line through a bounded reader queue,
  stores at most `max_chars` of kept diff text, and caps total
  stdout read at `max_chars + 64KB`; past the cap the git process
  tree is terminated and the result is marked `truncated` with the
  existing marker. A 60s monotonic deadline bounds wall time even
  if the child goes silent, with tree termination on expiry or cap.
  File and excluded lists are still collected per segment header
  while streaming, and the no-HEAD empty-tree fallback is kept.
  A regression test diffs a 6000-line change with
  `max_chars=1000` and asserts bounded output, the truncated flag
  and marker, and the file list. This supersedes the earlier
  single-subprocess 60s `subprocess.run` timeout for diffs (status
  still uses the bounded `subprocess.run` path, now sanitized).
- P-D fixed (launcher session reaping). `get_session`,
  `list_sessions`, `read_session_output`, `stop_session`, and the
  launch-time eviction sweep now poll running sessions: a
  naturally exited child is reaped to status `exited` with
  `exit_code` (also mirrored as `returncode`), its process handle
  is released via `wait()`, and its log handle is closed and
  dropped from the record. `read_session_output` also returns
  `exit_code`. Eviction can now drop `exited` sessions (the sweep
  excludes the just-launched session, which still returns
  `running`), and stopping an already-exited session returns it
  without terminating the dead process. Regression tests cover a
  short-lived fake session reaped on get/list/output with the log
  handle closed, and a running session left untouched.
- P-E fixed (HTTPError close). `channels._default_transport` reads
  then closes the `HTTPError` in a `finally`, so provider error
  responses release their socket immediately instead of at GC. The
  same read-then-close finally was applied to the matching client
  path in `client.py`. Regression test asserts a fake HTTPError
  body is read and its file closed.
- P-F fixed (tray quit ordering). A tunnel-manager holder dict is
  now assigned before any tray thread starts: `_run_server` accepts
  `tunnel_holder` and publishes the manager into it immediately
  after construction (before servers, the auto-tunnel thread, and
  the `on_started` tray callback), `_launch` creates the holder
  and assigns it in its tray-started callback before calling
  `_start_tray_thread`, and `_start_tray_thread` assigns the holder
  before creating its thread and resolves the manager through the
  holder in the quit handler. Combined with the P-A generation
  guard, a Quit picked during tunnel startup stops the manager
  and kills the just-created cloudflared instead of racing its
  publication. Regression tests assert the holder is populated
  before the fake tray thread first runs (and stops the manager on
  quit), and that `_run_server` publishes the holder before
  invoking `on_started`.

Validation: targeted processes tests
(`TunnelPumpTests`, `GitPoisonEnvTests`, `LauncherReapTests`,
`ChannelHttpErrorCloseTests`, `TrayHolderTests`, plus updated
`GitctxTests`) pass in seconds, including the grandchild stop
probe; `python -m unittest discover -s tests` after these changes
ran 402 tests (391 previous plus 11 new processes tests) OK in
85s. No commit was made.
