# Measure subscription value without guessing what a token costs

`python3 scripts/value.py enable` opts the current OS user into a shared private ledger
(`$XDG_STATE_HOME/autorouter/value.jsonl`, default `~/.local/state/autorouter/`).
Install the updated OpenCode and Hermes plugins. `disable` stops new observations without
deleting history. Both adapters use the same state directory. No prompts, raw session or
account IDs, shell commands, files, credentials, tool output or response bodies go into it.

```sh
python3 scripts/value.py sample             # read both account meters; no inference
python3 scripts/value.py report --days 7
```

Go uses OpenCode's active workspace usage endpoint. Plus uses the signed-in Codex app
server's read-only `account/read` and `account/rateLimits/read` methods. Unavailable
observations are **unknown**, not zero. Schedule `sample` (e.g. every six hours) for
longitudinal observations. Deltas need two readings of the **same account, pool and
window reset**. They measure the whole account, including other clients. Do not add
Go and Plus percentages, infer a monthly Plus allowance from a weekly limit, or
attribute a shared-window delta to an individual task. A percentage gauge read after
a request is not a hard spending limit.

The report counts observed OpenCode steps, scheduled retries, Hermes API completions/errors,
child completions, input/output tokens as reported by each harness and measured duration.
It does **not** count unobservable provider retries, every auxiliary request, or make a claim
about bills. A completed request isn't a passed check. The latest recorded result of each
distinct `(harness,session,check,command/workdir)` is reported separately from all check runs.
Existing sessions without observations have unknown cost and outcome; no conversation is
imported in retrospect.

## Resume the same failed check without reclassifying the work by wording alone

Run a trusted, relevant local verifier on the working tree; no shell is invoked by the recorder.
Choose the correct session ID (`--harness opencode` or `hermes`). Use the **same** directory,
command and check name before and after one focused correction:

```sh
python3 /path/to/AutoRouter/scripts/value.py check --harness opencode --session "$SESSION" \
  --name unit --phase initial -- python3 -m unittest tests.test_parser
# Make one correction, then run exactly the same check with --phase correction.
```

Only exit 0 = passed or exit 1 = failed; other exits are unknown. Use a verifier whose
exit 1 indicates a failed assertion, not an infrastructure failure. The caller labels the
correction; this does not prove that a diff changed. If both checks fail, start the next
prompt **in that session** with the line `@resume-check unit`, followed by the blocker.
On an eligible automatic OpenCode root, the gate requests at least T3 (normal configured
tier fallback still applies); on Hermes AutoRouter the root requires a specialist.
Existing high-risk overrides remain. A manual model, unrelated session, different command,
newer pass/unknown or evidence older than 24h cannot trigger this promotion. The marker
makes intent explicit: yesterday's failed test shouldn't upgrade today's unrelated task.
No plugin executes a command from a prompt or autonomously retries work.

## Compare policies offline first

```sh
python3 eval/run_eval.py --self-test --arms workhorse_control,autorouter,evidence_rescue
```

The two new opt-in arms share a three-generation-attempt ceiling, feedback, workspace and
checks. `workhorse_control` stays on the workhorse. `evidence_rescue` gives it one correction
and promotes only if a named behavioral check fails both times; security/data-loss tasks
start strong. Adapter/sandbox failures are not escalation evidence. `autorouter` is the
existing gate baseline, which can stop earlier. These are generation-attempt ceilings, not
provider-call limits. **Stub results are not model-quality evidence.** The default eval
arms and the normal installed model selections are unchanged. Do not run a measured pilot
under a hard percentage budget unless the subscription has an enforceable per-request bound
or provider-side spending control; never substitute estimated list prices.
