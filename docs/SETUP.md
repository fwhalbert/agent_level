# Setup and task evidence

## Global Codex configuration

Requires Git and Python 3.9+ on Linux or macOS. From the source checkout:

```bash
./agent-level setup
```

Setup adds this block to `~/.codex/AGENTS.md`, using the checkout's actual path:

```markdown
## agent_level: automatic task evidence

Read and follow the task evidence workflow in:
@/absolute/path/to/agent_level/AGENTS.md
```

Existing personal rules are preserved. Repeating setup updates the reference
without duplicating it. `CODEX_HOME` changes the default configuration directory;
`./agent-level setup --codex-home /path/to/codex-home` overrides it explicitly.
Start a new Codex session after setup. The agent must read and follow the
referenced workflow; the reference does not run an evaluation by itself.

Setup does not install packages, create venvs, register hooks, or write project
instructions. It prints a command that runs this checkout directly. Keep the
checkout available and rerun setup after moving it. macOS Python 3.9 supplied by
Apple's Command Line Tools is supported. Quote paths containing spaces.

For Claude Code, add the same reference to `~/.claude/CLAUDE.md` manually.
To provide the current session ID to the recorder, merge this entry into the
`SessionStart` hooks in `~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"/absolute/path/to/agent_level/agent-level\" record claude-session",
            "timeout": 5
          }
        ]
      }
    ]
  }
}
```

The hook exports the supplied session ID into Claude Code's Bash environment.
Start a new session and check `session_id_available` with `doctor --source claude`.
Preserve unrelated hooks and settings when replacing an older Agent Level notice hook.
[Claude Code SessionStart reference](https://code.claude.com/docs/en/hooks#sessionstart).

## Direct source commands

Replace the checkout and workspace paths below with your actual paths. No
installation, environment activation, or PATH change is required:

```bash
python3 /absolute/path/to/agent_level/agent-level --project-dir "/path/to/your project"
python3 /absolute/path/to/agent_level/agent_level_record.py --help
```

The analyzer can be used without setup. It reads existing activity without
registering hooks or modifying instructions. With no `--project-dir`, the public
CLI assesses the current directory. The recording commands are documented in
[the task evidence workflow](../AGENTS.md).

New records default to `<workspace>/.out/agent_level/tasks/`. Use `--records-dir`
on `record start`, `record locate`, `record review-plan`, `doctor`, and report
commands to select a different workspace-relative directory. Set
`AGENT_LEVEL_RECORDS_DIR` to share that setting across commands. Reports and
lookup also discover the default store and old `out/agent_level/tasks/`,
`.codex/agent_level/tasks/` and `.claude/agent_level/tasks/` directories. Keep the configured directory Git-ignored.
Captured acceptance output may contain sensitive information.

```bash
python3 /absolute/path/to/agent_level/agent-level doctor --workspace "/path/to/your project" --source codex
```

`doctor` makes a temporary write in the configured store and removes the probe.
It reports Git ignore status, matching instruction files or references, session ID
availability, and discoverable records. Verify actual instruction loading inside
the client. Existing task paths still work with `record finish` and `record review`.

## Migration from project installation

Run the global setup command once. `setup --project-dir` and `setup --venv` are no
longer supported. The `--project-dir` option remains available for analysis and
report generation.

Setup leaves existing project files and venvs untouched. Remove only old
Agent Level instruction blocks and notice hook entries that you no longer need;
preserve other project rules and hooks. Keep existing task records. Do not delete
a shared project venv just to migrate Agent Level. Use source commands for future
recording and reports, including `finish --task-dir` for existing task directories.

## Existing commands

`./agent-level` and `python3 bootstrap.py` run from a source checkout. Global setup
requires the checkout; a standalone wheel cannot provide a reference to its source
`AGENTS.md`.

Previously installed `agent-level-assess`, `agent_level_assess.py`,
`agent-level-record`, and `agent-level-session-notice` remain available.
`python3 /absolute/path/to/agent_level/assess.py` runs the legacy analyzer directly.
Legacy assessment entrypoints retain the title `AI Engineering Assessment` and
filename `ai-engineering-assessment.html` for compatibility.

Use `--source claude|codex|all`, `--since`, `--until`, `--days`, and
`--format html|txt|md|json|txt+html` to select data and output. `--output -` writes
one format to stdout; progress goes to stderr. `--report-name` overrides the title
and default filename. The analyzer never executes commands found in logs.

Add `--serve` to serve a file-based HTML report over HTTP and print an intranet
browser URL. The command stays running until Ctrl+C. Defaults are `--host 0.0.0.0`
and `--port 8000`; use `--host 127.0.0.1` for local access or `--port 0` to select
a free port. Only the generated HTML file is served. `--serve` requires `html`
or `txt+html` output and cannot be combined with `--output -`.
