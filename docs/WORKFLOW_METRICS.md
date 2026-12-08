# Workflow metrics and review

Package and CLI version remain `1.0.0`; the heuristic ruleset remains `1.0`.
These additions do not change the L0–L7 gates or establish independent audit.

## Verification and trace coverage

JSON reports expose `verification_coverage` and `tool_observability`; HTML,
text and Markdown show the same observations.

- `edited_sessions` counts sessions with visible edit calls in the selected scope.
  The final-edit metric excludes calls whose known paths only target the selected
  project's root `COWORK.md`. Mixed or unknown paths still count. The legacy
  engineering-level signals retain all visible edit calls.
- `final_edit_verified_sessions` requires a recognized build/test invocation after
  the last observed edit in the same source and session. `edit → test → edit`
  retains the older engineering-session signal but has no final-edit coverage.
- `final_edit_verification_coverage` divides these sessions by visible edited
  sessions. It is null when that denominator is empty.
- Passed, failed and unknown final results describe the latest recognized
  verification invocation after the last observed edit. Missing ordering or
  missing returns remain unknown. Build and test attempts are also shown separately.

The parser cannot prove that a check covers the changed code or that the task was
accepted. It does not bind verification to a source snapshot. Date and project
filters restrict the observations; changes outside the selected logs remain unknown.

Codex session records, supported public JSONL events and explicit nested tool
events are read as data. Logged JavaScript is never evaluated. An orchestration
call is fully expanded only when an explicit complete trace is available; partial
nested events do not erase its visibility gap. Expansion coverage measures observed
orchestration calls, not the fraction of all real tools successfully captured.
Zero recognized verification calls with opaque orchestration does not mean no
verification took place.

The public `codex exec --json` stream normally has no per-event timestamps or
project cwd. Such events can supply call counts and explicit returns, but final
edit chronology remains unknown. Project filtering requires a recorded cwd;
date filtering requires timestamps. Capture these as structured metadata when
available instead of assigning the file's modification time to its events.
Supported nested output is an explicit `nested_tool_calls` array with call IDs,
tool names, inputs, timestamps and optional returns; only
`nested_tool_calls_complete: true` claims a complete expansion.

Recorder verification includes `agent-level-record finish`, `agent-level record
finish`, `python3 agent_level_record.py finish` and `python3 -m agent_level_record
finish`, including supported shell wrappers. Help and `--unknown` invocations do
not run acceptance and are excluded. Recorder exit code 2 is an unknown result,
not an acceptance failure. Recognition changes affect historical coverage; compare
both windows with the same analyzer before attributing a change to agent behavior.

## Token roles

`model_usage.models` and `daily` retain the existing model breakdown. `roles` and
`daily_roles` split usage into `executor`, `auto_review`, `subagent` and `unknown`
from recorded metadata. Missing role information is not inferred from a model name.

Input includes cache read and creation tokens. Reports show uncached input, cache
read, cache creation, output, and separately reported reasoning. Reasoning is an
output subset and is not added again to total tokens. Missing reasoning reporting
does not establish zero reasoning. Token/output ratios are diagnostic, not targets.

Combined adds provider totals; it does not deduplicate tasks across providers or
join cross-provider edit/verify chains. Auto-review usage describes permission
review, not independent requirements acceptance. Token counts are not monetary
costs. Logs and task outcomes may cover different populations, so the report does
not divide all historical token usage by unrelated successful task records.

## Acceptance standard provenance

Register the standard and real execution conditions before implementation. The
recorder accepts optional provenance flags:

```bash
agent-level record start \
  --repo /absolute/path/to/project --source codex \
  --model unknown --reasoning-effort unknown --harness-version unknown \
  --criteria 'The registered tests cover the required behavior and regression cases' \
  --criteria-version 1 --criteria-author unknown \
  --criteria-review-source unknown --criteria-reviewer unknown \
  --timeout 300 -- python3 -m unittest discover -s tests -v
```

Use actual known values. Review source may be `human`, `independent_model`,
`template`, `self` or `unknown`; a declaration does not prove review happened or
that an independent model is correct. `--criteria-review-ref` can record the review's
local reference. Codex reads `CODEX_SESSION_ID` and Claude Code reads the value
provided by the [SessionStart hook](SETUP.md#global-codex-configuration). Explicit
`--session-id` values override the environment and can be repeated to link multiple sessions.

Use one of these templates with concrete `--criteria` plus the corresponding
command after `--`. The registered plan freezes the template name, version,
criteria, and command.

| `--template` | What to specify for `dot_ws` |
| --- | --- |
| `script-test` | Name the test cases and behavior. Use the workspace Python environment and the relevant test target. |
| `firmware-build` | Name the firmware target, configuration, and required artifacts. Run the workspace build wrapper. |
| `device-function` | Identify the hardware and firmware, stimulus, observations, and pass thresholds. Use the authorized device check. |

Reuse `--issue` across distinct attempts. Each attempt keeps its own verdict.
The report uses an opaque issue reference. Use `record locate --workspace PATH
--issue ISSUE` to find the associated local attempts.

New registrations retain a hash-linked frozen plan. Finish checks that the
registered criteria, command and scoring conditions have not changed before
running acceptance. Existing records without this addition remain readable and
their missing provenance remains unknown. This local consistency check cannot
prevent a party that controls all files from rewriting the evidence.

## Human review and interventions

Human review is a separate retrospective operation after finish:

```bash
agent-level record review --task-dir /absolute/path/to/task --review-file review.json
```

The input is a typed human-authored review. Do not have an agent invent a human
verdict or mark its own review as human. Review records are appended with hashes;
the acceptance verdict and its evidence are preserved. Missing intervention counts
stay unknown. Use the documented fields in [the task protocol](ANTHROPIC.md) to
record selection, reviewer, time, result and intervention types/counts.

Generate a reproducible review plan, then have people review the selected tasks:

```bash
agent-level record review-plan --workspace /absolute/path/to/workspace --seed 20260930
```

The plan includes all failures and unknowns plus a random 20% of successes within
evaluation groups, rounded up. Record the selection method; generating the plan
does not perform human review or claim that a fixed sample percentage proves quality.

## Delivery retrospective

```bash
./agent-level retrospective --workspace . --source codex
```

This reads daily task records in the selected workspace. Use `--format json`
for the data. The offline HTML report also shows delivery feedback above the
level view. Text and Markdown reports include it with task outcomes.

1. At registration, use `--task-type` for a comparable family of work. When
   the whole acceptance command runs a reusable check, give it a stable local
   name with `--regression-check`. For example, a setup change in this checkout
   can register the existing idempotency test:

   ```bash
   ./agent-level record start --repo . --source codex --model unknown \
     --task-type setup --regression-check setup-idempotency-v1 \
     --criteria 'Applying setup twice preserves personal rules, permissions and generated content.' \
     -- python3 -m unittest tests.test_bootstrap.TestBootstrap.test_global_setup_creates_only_one_reference_and_preserves_rules
   ```

   Use the actual model when known. Keep the same check name for the same
   behavior and change it when the contract changes. The outcome covers the
   entire registered command. Reuse `--issue` to link retries.
2. Finish the registered command as usual. When a person reviews the first
   delivered artifact, append their feedback to **that attempt** using
   `record review`. `first_delivery` is `usable` or `needs_rework`. Omit it
   for a later fix, an internal attempt, or an unknown decision. Each review
   describes the observations for that attempt in full. The latest valid
   review by timestamp supplies the current observations.
3. For a real intervention, its `stage` can be `specification`,
   `implementation` or `delivery`. A local `note` can say what the person
   pointed out. `minutes` covers the whole entry's count. A `suggested_check`
   names a check that could catch the issue next time. Use that same name on
   the next relevant registration to connect the suggestion with actual runs.

For example, these are **illustrative fields** in a human review. Supply the
reviewer's actual observations and the required review metadata from the
[review protocol](ANTHROPIC.md#frozen-standards-and-retrospective-human-review).

```json
{
  "first_delivery": "needs_rework",
  "human_interventions": 1,
  "interventions": [{
    "type": "correction", "stage": "delivery", "count": 1, "minutes": 3,
    "note": "Applying setup twice added another copy of the instructions.",
    "suggested_check": "setup-idempotency-v1"
  }]
}
```

For a decision or correction during normal work, append a feedback event directly to the attempt. The same event ID and fields can be submitted again safely. For example:

```bash
./agent-level record feedback --task-dir "$task_dir" --event-id window-choice --stage specification --type clarification
./agent-level record feedback --task-dir "$task_dir" --event-id first-correction --first-delivery needs_rework --stage delivery --type correction
./agent-level retrospective --workspace . --day today
```

An event records one observed intervention. Its minutes can be unknown. An event alone makes no claim about the total number of interventions or a human audit of the grader. A full review with an explicit intervention count takes precedence over event details for that attempt. Its explicit first-delivery verdict also takes precedence. Attach later feedback to the first delivered attempt. The local day filter selects attempts by registration time, including feedback received later about those attempts.

The repeated scripts table counts distinct attempts whose frozen acceptance commands directly name the same repository script, including common shell command chains. It counts registrations, even when a shell skips a branch. It does not inspect wrapper contents or assign the command's verdict to an individual script. Use `record locate --workspace PATH --script-ref REF` to resolve a script locally.

First-delivery coverage uses observed daily attempts in scope. Multiple
attempts on one issue count separately. Missing feedback stays unknown.
The rework list identifies the attempts where acceptance passed and the
person still requested changes. Timing totals cover entries with minutes;
the timed count shows their coverage. Approvals and corrections have separate
rows. Suggested counts count distinct attempts, even if several interventions
named the same check. Later registrations count other tasks where the recorded
start is strictly after a visible suggestion's review time. Pass, fail and
unknown columns cover all registrations of that check in scope. The records
track declared reuse. Measuring time saved requires a separate comparison.

Reports display opaque check references. Resolve one locally to inspect the
records containing the suggested check, its private note or its registered command:

```bash
./agent-level record locate --workspace . --check-ref check-0123456789abcdef
```

## Diagnose a result

Groups have stable opaque `group_id` values based on evaluation conditions.
Failure/unknown diagnostics expose opaque `task_ref` and `trial_ref` values, fixed
reason labels and outcomes. Display order does not identify a group.

Reasons distinguish acceptance failure, timeout, interruption, launch failure,
output limits and missing evidence. Requirement, environment and grader problems
are human-review categories; they are not inferred from a failed exit code.
`verification_unavailable` also labels a manually skipped acceptance attempt;
it does not establish that a grader failed. Closing an interrupted `grading`
attempt with `--unknown` defaults to `interruption`, unless `--reason` is supplied.
For local collector records, reason labels come from the hash-checked journal;
an unchecked label in `results.json` cannot override it. Missing or altered
journals remain evidence problems rather than diagnosed environment failures.

Resolve a task reference explicitly in the local workspace:

```bash
agent-level record locate --workspace /absolute/path/to/workspace --task-ref task-REFERENCE
```

Inspect that directory's `results.json`, `journal.json` and `check.log` when
present. Check the frozen command, cwd, exit code, timeout and recorded error;
resolve the actual missing dependency, executable, device or evidence before a
new acceptance attempt. Use `finish --unknown ... --reason REASON` to close an
unfinished attempt only when verification cannot be completed. Completed records
are preserved: register and finish a new task after fixing the cause. Do not
rewrite an old unknown as a pass or infer historical human interventions.

Default reports omit raw task/session IDs, commands, criteria and record paths.
Opaque references are pseudonymous identifiers, not a guarantee of anonymity.
The explicit local lookup reveals the matching record directory for inspection;
the evaluator remains read-only and never executes imported evidence.
