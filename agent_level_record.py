"""Record daily task acceptance evidence separately from the read-only evaluator."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import selectors
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from assessment.evidence import (MAX_EVIDENCE_BYTES, TASK_TYPES, EvidenceReader,
                                 FIRST_DELIVERY_RESULTS, INTERVENTION_STAGES, INTERVENTION_TYPES,
                                 registration_definition, trace_scope, valid_feedback, valid_human_review, valid_label)
from assessment.collection import load_project_evals, record_store, records_directory


TEMPLATES = {
    'script-test': ('1', 'The registered script checks the named behavior and regression cases. '
                    'Its result applies to those cases in the recorded environment.'),
    'firmware-build': ('1', 'The registered build verifies the named firmware target and configuration. '
                        'The result covers the build and declared artifacts. Device behavior requires its own check.'),
    'device-function': ('1', 'The registered device check verifies the named behavior on the specified hardware '
                         'and firmware using the declared observations and pass conditions.'),
}
SESSION_ENV = {'codex': 'CODEX_SESSION_ID', 'claude': 'AGENT_LEVEL_CLAUDE_SESSION_ID'}


def now():
    return datetime.now(timezone.utc).isoformat()


def write_json(directory, name, value):
    raw = (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError('record exceeds evidence size limit')
    temporary = directory / ('.' + name + '.' + uuid4().hex)
    try:
        with temporary.open('xb') as stream:
            stream.write(raw)
        temporary.replace(directory / name)
    finally:
        temporary.unlink(missing_ok=True)
    return {'evidence_ref': name, 'evidence_sha256': hashlib.sha256(raw).hexdigest()}


def file_snapshot(repo, names):
    reader = EvidenceReader(repo) if Path(repo).is_dir() and not Path(repo).is_symlink() else None
    snapshot = {}
    for name in names:
        path = Path(name)
        if path.is_absolute() or not path.parts or '..' in path.parts or '.git' in path.parts:
            raise ValueError('observe-file requires a repository-relative worktree file')
        try:
            snapshot[str(path)] = reader.file_digest(path) if reader else 'unknown'
        except FileNotFoundError:
            snapshot[str(path)] = 'absent'
        except (OSError, ValueError):
            snapshot[str(path)] = 'unknown'
    return snapshot


def start(args):
    repo = args.repo.expanduser().resolve(strict=True)
    workspace = (args.workspace or repo).expanduser().resolve(strict=True)
    if not repo.is_dir() or not workspace.is_dir() or not repo.is_relative_to(workspace):
        raise ValueError('workspace must be the repo or an ancestor directory')
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        raise ValueError('timeout must be positive and finite')
    if any(not value.strip() for value in (args.model, args.reasoning_effort,
                                           args.harness_version, args.criteria)):
        raise ValueError('model, reasoning effort, harness version and criteria must not be empty')
    review_source = args.criteria_review_source or ('template' if args.template else 'unknown')
    version = args.criteria_version if args.criteria_version is not None else 'unknown'
    standard = dict(version=version, author=args.criteria_author,
                    review_source=review_source,
                    reviewer=args.criteria_reviewer, review_ref=args.criteria_review_ref)
    if any(not value.strip() for value in standard.values()):
        raise ValueError('acceptance standard metadata must not be empty; use unknown when unavailable')
    if standard['review_source'] in ('human', 'independent_model') and standard['reviewer'] == 'unknown':
        raise ValueError('a declared human or independent model review requires a reviewer identity')
    command = args.check[1:] if args.check[:1] == ['--'] else args.check
    criteria = args.criteria
    if args.template:
        if not command or args.criteria_version is not None:
            raise ValueError('a template needs a check command and supplies its own criteria version')
        version, scope = TEMPLATES[args.template]
        standard.update(template=args.template, version=version)
        criteria = scope + '\n\n' + criteria
    if args.issue is not None and not args.issue.strip():
        raise ValueError('issue must not be empty')
    if args.regression_check is not None and (not valid_label(args.regression_check) or not command):
        raise ValueError('a regression check needs a nonempty name and an acceptance command')
    if any(not item.strip() for item in args.session_id):
        raise ValueError('session IDs must not be empty')
    session_id = os.environ.get(SESSION_ENV[args.source], '').strip()
    session_ids = args.session_id or ([session_id] if session_id else [])
    baseline = file_snapshot(repo, args.observe_file) if args.observe_file else {}
    store = record_store(workspace, records_directory(args.records_dir), create=True)
    task_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid4().hex[:12]
    directory = store / task_id
    directory.mkdir(mode=0o700)
    task = dict(task_id=task_id, repo=str(repo), source=args.source, model=args.model,
                reasoning_effort=args.reasoning_effort,
                harness_version=args.harness_version, suite_id='daily', suite_version='1',
                evaluation_mode='daily', acceptance_criteria=criteria,
                acceptance_standard=standard,
                required_graders=['acceptance'], planned_trials=1,
                check_command=command, check_timeout_seconds=args.timeout,
                trials=[dict(trial_id=task_id + '-1', timestamp=now(), status='running',
                             artifact_id=task_id, transcript_kind='collector_journal', graders=[],
                             session_ids=list(dict.fromkeys(session_ids)))])
    if args.issue is not None:
        task['issue'] = args.issue.strip()
    if args.task_type:
        task['task_type'] = args.task_type
    if args.regression_check is not None:
        task['regression_check'] = args.regression_check.strip()
    if baseline:
        task['file_baseline'] = baseline
    frozen = dict(kind='acceptance_registration', frozen_at=now(), definition=registration_definition(task))
    if args.source == 'claude':
        frozen['trace_scope'] = trace_scope(task['trials'][0])
    task['acceptance_registration'] = write_json(directory, 'registration.json', frozen)
    task['trials'][0]['acceptance_registration'] = dict(task['acceptance_registration'])
    write_json(directory, 'results.json', dict(schema_version='1.1', collector='daily-v1', tasks=[task]))
    print(directory)
    return 0


class OutputLimitExceeded(Exception):
    pass


class AcceptanceLaunchFailed(Exception):
    pass


def run_check(command, cwd, timeout, output):
    """Capture bounded output while enforcing a deadline on the process group."""
    try:
        process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        raise AcceptanceLaunchFailed(str(exc)) from exc
    deadline = time.monotonic() + timeout
    completed = False
    try:
        with process.stdout, selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            written = 0
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                for key, _ in selector.select(remaining):
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    available = MAX_EVIDENCE_BYTES - written
                    output.write(chunk[:available])
                    written += min(len(chunk), available)
                    if len(chunk) > available:
                        raise OutputLimitExceeded()
            code = process.wait(timeout=max(0, deadline - time.monotonic()))
            completed = True
            return code, False, None
    except subprocess.TimeoutExpired:
        return None, True, 'acceptance timed out'
    except KeyboardInterrupt:
        return None, False, 'acceptance interrupted'
    except OutputLimitExceeded:
        return None, False, 'acceptance output exceeds evidence size limit'
    finally:
        if not completed:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


def finish(args):
    directory = args.task_dir.expanduser().absolute()
    if any(p.is_symlink() for p in (directory, *directory.parents)):
        raise ValueError('record directories must not be symlinks')
    with (directory / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = directory / 'results.json'
        if path.is_symlink() or path.stat().st_size > MAX_EVIDENCE_BYTES:
            raise ValueError('invalid task record')
        ledger = json.loads(path.read_text())
        if ledger.get('collector') != 'daily-v1' or len(ledger.get('tasks', [])) != 1:
            raise ValueError('expected a daily-v1 single-task record')
        task = ledger['tasks'][0]
        trial = task['trials'][0]
        if trial['status'] != 'running' and not (args.unknown and trial['status'] == 'grading'):
            raise ValueError('task already finalized or grading; use a new task for another acceptance run')
        frozen_ok, _ = EvidenceReader(directory).verify_registration(task)
        if (not frozen_ok or (task.get('acceptance_registration') is not None
                and trial.get('acceptance_registration') != task['acceptance_registration'])):
            raise ValueError('registered acceptance definition was modified or its evidence is unavailable')
        command = task['check_command']
        if not command and not args.unknown:
            raise ValueError('no acceptance command registered; finish with --unknown REASON')
        if args.unknown is not None and not args.unknown.strip():
            raise ValueError('unknown reason must not be empty')
        journal = dict(kind='collector_journal', task_id=task['task_id'],
                       acceptance_criteria=task['acceptance_criteria'], started_at=trial['timestamp'],
                       command=command, cwd=task['repo'])
        if task.get('acceptance_registration'):
            journal['registration_sha256'] = task['acceptance_registration']['evidence_sha256']
        exit_code, timed_out, error = None, False, args.unknown
        reason = (args.reason or ('interruption' if trial['status'] == 'grading'
                                  else 'verification_unavailable')) if args.unknown else None
        started = time.monotonic()
        if task.get('file_baseline') and task.get('acceptance_registration'):
            journal['files_before_check'] = file_snapshot(task['repo'], task['file_baseline'])
        if args.unknown:
            trial['status'] = 'interrupted'
        else:
            trial['status'] = 'grading'
            write_json(directory, 'results.json', ledger)
            try:
                with (directory / 'check.log').open('xb') as output:
                    exit_code, timed_out, error = run_check(
                        command, task['repo'], task['check_timeout_seconds'], output)
                output_path = directory / 'check.log'
                if output_path.stat().st_size > MAX_EVIDENCE_BYTES:
                    error = 'acceptance output exceeds evidence size limit'
                else:
                    journal['output_ref'] = 'check.log'
                    journal['output_sha256'] = hashlib.sha256(output_path.read_bytes()).hexdigest()
            except AcceptanceLaunchFailed as exc:
                error = str(exc)
                reason = 'launch_failure'
            except OSError as exc:
                error = str(exc)
                reason = 'evidence_missing'
            if exit_code is not None and exit_code < 0:
                error = 'acceptance terminated by signal'
                reason = 'interruption'
            if error and reason is None:
                reason = ('timeout' if timed_out else
                          'interruption' if error == 'acceptance interrupted' else
                          'output_limit' if error == 'acceptance output exceeds evidence size limit' else
                          'evidence_missing')
            trial['status'] = 'error' if error else 'completed'
        if 'files_before_check' in journal and not args.unknown:
            journal['files_after_check'] = file_snapshot(task['repo'], task['file_baseline'])
        journal.update(finished_at=now(), exit_code=exit_code, timed_out=timed_out, error=error,
                       failure_reason=reason)
        if reason:
            trial['failure_reason'] = reason
        trace = write_json(directory, 'journal.json', journal)
        trial.update(transcript_ref=trace['evidence_ref'], transcript_sha256=trace['evidence_sha256'],
                     duration_seconds=time.monotonic() - started)
        if not error:
            passed = exit_code == 0
            if not passed:
                trial['failure_reason'] = 'acceptance_failed'
            evidence = write_json(directory, 'grader.json', dict(
                kind='command_result', grader_id='acceptance', grader_version='1',
                artifact_id=trial['artifact_id'], exit_code=exit_code, timed_out=False, passed=passed))
            grader = dict(grader_id='acceptance', version='1', type='code', passed=passed, **evidence)
            trial['graders'] = [grader]
            outcome = write_json(directory, 'outcome.json', dict(
                kind='task_outcome', artifact_id=trial['artifact_id'], passed=passed,
                graders=[dict(grader_id='acceptance', sha256=evidence['evidence_sha256'])]))
            trial['outcome'] = dict(passed=passed, **outcome)
        write_json(directory, 'results.json', ledger)
        print(json.dumps(dict(task_dir=str(directory), status=trial['status'],
                              passed=trial.get('outcome', {}).get('passed'), error=error), ensure_ascii=False))
        return 2 if error else (0 if passed else 1)


@contextmanager
def locked_trial(directory):
    if any(p.is_symlink() for p in (directory, *directory.parents)):
        raise ValueError('record directories must not be symlinks')
    with (directory / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = directory / 'results.json'
        if path.is_symlink() or path.stat().st_size > MAX_EVIDENCE_BYTES:
            raise ValueError('invalid task record')
        ledger = json.loads(path.read_text())
        if ledger.get('collector') != 'daily-v1' or len(ledger.get('tasks', [])) != 1:
            raise ValueError('expected a daily-v1 single-task record')
        trial = ledger['tasks'][0]['trials'][0]
        yield path, ledger, trial


def feedback(args):
    directory = args.task_dir.expanduser().absolute()
    with locked_trial(directory) as (path, ledger, trial):
        event = dict(trial_id=trial['trial_id'], event_id=args.event_id)
        for key in ('first_delivery', 'stage', 'type', 'minutes'):
            value = getattr(args, key)
            if value is not None:
                event[key] = value
        if not valid_feedback(event, trial['trial_id']):
            raise ValueError('supply first delivery or an intervention with stage and type; minutes must be finite and nonnegative')
        if args.first_delivery and trial['status'] in ('running', 'grading'):
            raise ValueError('record first delivery on the finished attempt shown to the user')
        events = trial.setdefault('feedback_events', [])
        reader = EvidenceReader(directory)
        for prior in events:
            if not reader.verify_feedback(trial, prior):
                raise ValueError('existing feedback evidence is invalid')
            if prior['event_id'] == args.event_id:
                if all(prior.get(k) == event.get(k) for k in ('first_delivery', 'type', 'stage', 'minutes')):
                    return 0
                raise ValueError('event ID already used for different feedback')
            if args.first_delivery and prior.get('first_delivery'):
                raise ValueError('first delivery feedback already recorded on this attempt')
        event['recorded_at'] = now()
        reference = write_json(directory, 'feedback-' + uuid4().hex + '.json', event)
        events.append(dict(event, **reference))
        write_json(directory, path.name, ledger)
    return 0


def review(args):
    """Append declared human review without altering acceptance artifacts or verdicts."""
    directory = args.task_dir.expanduser().absolute()
    review_path = args.review_file.expanduser()
    with review_path.open('rb') as stream:
        raw = stream.read(MAX_EVIDENCE_BYTES + 1)
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError('review exceeds evidence size limit')
    record = json.loads(raw)
    allowed = {'type', 'reviewer', 'reviewed_at', 'result', 'selection', 'failure_category',
               'human_interventions', 'interventions', 'first_delivery'}
    if not valid_human_review(record) or set(record) - allowed:
        raise ValueError('invalid typed human review; see the documented review JSON fields')
    with locked_trial(directory) as (path, ledger, trial):
        if trial.get('status') in ('running', 'grading'):
            raise ValueError('finish the acceptance attempt before recording retrospective review')
        reference = write_json(directory, 'review-' + uuid4().hex + '.json', record)
        trial.setdefault('human_reviews', []).append(dict(record, **reference))
        write_json(directory, 'results.json', ledger)
    print(json.dumps(dict(task_dir=str(directory), human_review_recorded=True), ensure_ascii=False))
    return 0


def assess_daily_records(data, reader, source='all', since=None, until=None):
    from assessment.anthropic import assess
    from assessment.logs import Metrics, merge_metrics
    metrics = merge_metrics([Metrics('codex'), Metrics('claude')]) if source == 'all' else Metrics(source)
    return assess(metrics, data, since=since, until=until, evidence_reader=reader)


def retrospective(args):
    from assessment.collection import DISCOVERY_NOTE
    from assessment.delivery import delivery_text
    workspace = args.workspace.expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError('workspace must be a directory')
    data, reader, discovery = load_project_evals(workspace, args.records_dir)
    since = until = None
    if args.day:
        day = date.today() if args.day == 'today' else date.fromisoformat(args.day)
        midnight = datetime.combine(day, datetime.min.time())
        since, until = midnight.astimezone(), (midnight + timedelta(days=1)).astimezone()
    summary = assess_daily_records(data, reader, args.source, since, until)['delivery_summary']
    if discovery.get('diagnostics'):
        print(DISCOVERY_NOTE, file=sys.stderr)
    if args.format == 'json':
        print(json.dumps(dict(summary, discovery=discovery), indent=2))
    else:
        print(delivery_text(summary))
    return 0


def locate(args):
    """Resolve an explicit opaque report reference to local evidence."""
    from assessment.anthropic import script_references, task_reference
    workspace = args.workspace.expanduser().resolve(strict=True)
    data, reader, _ = load_project_evals(workspace, args.records_dir)
    matches = []
    references = {args.task_ref} if args.task_ref else set()
    if args.check_ref:
        report = assess_daily_records(data, reader)
        for task in report['task_diagnostics']:
            for trial in task['trials']:
                delivery = trial.get('delivery', {})
                if (args.check_ref == delivery.get('check_ref') or
                        any(args.check_ref == item['suggested_check_ref'] for item in delivery.get('interventions', []))):
                    references.add(task['task_ref'])
    for task in data['tasks'] if data else []:
        if args.script_ref:
            if reader.verify_registration(task)[0] and task.get('acceptance_registration'):
                path = script_references(task).get(args.script_ref)
                if path:
                    matches.append(str(Path(task['repo']) / path))
            continue
        matches_record = (task.get('issue') == args.issue if args.issue is not None
                          else task_reference(task) in references)
        if not matches_record:
            continue
        local = reader.task_readers.get(id(task))
        if local is not None:
            matches.append(str(local.root))
    for value in sorted(set(matches)):
        print(value)
    if not matches:
        raise ValueError('no locally discoverable record matches the supplied reference or issue')
    return 0


def review_plan(args):
    """Select all failed/unknown tasks and a reproducible 20% of successful tasks."""
    import random
    workspace = args.workspace.expanduser().resolve(strict=True)
    data, reader, _ = load_project_evals(workspace, args.records_dir)
    report = assess_daily_records(data, reader)
    mandatory, successful = [], []
    for task in report['task_diagnostics']:
        item = dict(task_ref=task['task_ref'], group_id=task['group_id'])
        if task['task_status'] == 'failure':
            mandatory.append(dict(item, selection='all_failure'))
        elif task['task_status'] == 'unknown':
            mandatory.append(dict(item, selection='all_unknown'))
        else:
            successful.append(item)
    groups = {}
    for item in successful:
        groups.setdefault(item['group_id'], []).append(item)
    rng = random.Random(args.seed)
    sampled, group_counts = [], []
    for group_id, items in sorted(groups.items()):
        items.sort(key=lambda item: item['task_ref'])
        n = math.ceil(len(items) * .2)
        sampled.extend(rng.sample(items, n))
        group_counts.append(dict(group_id=group_id, successful_tasks=len(items), sampled=n))
    selected = mandatory + [dict(item, selection='random_success') for item in sampled]
    print(json.dumps(dict(seed=args.seed, successful_task_fraction=.2, sample_scope='per_group',
                          success_sample_groups=group_counts,
                          selected=sorted(selected, key=lambda item: item['task_ref']),
                          successful_tasks=len(successful), reviewed=False), ensure_ascii=False))
    return 0


def claude_session(_args):
    env_file = os.environ.get('CLAUDE_ENV_FILE')
    if env_file:
        try:
            event = json.load(sys.stdin)
        except ValueError:
            return 0
        if not isinstance(event, dict) or event.get('hook_event_name') != 'SessionStart':
            return 0
        session_id = event.get('session_id')
        if isinstance(session_id, str) and session_id.strip():
            with Path(env_file).open('a', encoding='utf-8') as stream:
                stream.write(f'\nexport {SESSION_ENV["claude"]}={shlex.quote(session_id.strip())}\n')
    return 0


def doctor(args):
    from auto_eval_session_notice import enabled, has_instructions
    workspace = args.workspace.expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError('workspace must be a directory')
    relative = records_directory(args.records_dir)
    data, reader, counts = load_project_evals(workspace, relative)
    source_records = sum(task.get('source') == args.source and id(task) in reader.task_readers
                         for task in data['tasks']) if data else 0
    try:
        store = record_store(workspace, relative, create=True)
        with tempfile.TemporaryDirectory(dir=store, prefix='.probe-') as probe:
            Path(probe, 'results.json').write_text('{}', encoding='utf-8')
        write_error = None
    except (OSError, ValueError) as exc:
        write_error = str(exc)
    ignored = None
    try:
        check = subprocess.run(['git', '-C', str(workspace), 'check-ignore', '-q', '--',
                                str(relative / '.probe' / 'results.json')], capture_output=True, timeout=5)
        if check.returncode in (0, 1):
            ignored = check.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        pass
    if args.source == 'codex':
        def instruction_file(directory):
            override = directory / 'AGENTS.override.md'
            return override if override.is_file() and override.stat().st_size else directory / 'AGENTS.md'

        home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser()
        instruction = instruction_file(home)
        workspace_instructions = any(has_instructions(instruction_file(parent), set())
                                     for parent in (workspace, *workspace.parents))
    else:
        home = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude').expanduser()
        instruction = home / 'CLAUDE.md'
        workspace_instructions = enabled(workspace)
    print(json.dumps(dict(source=args.source, records_dir=str(workspace / relative), writable=write_error is None,
                          write_error=write_error, git_ignored=ignored, workspace_instructions_found=workspace_instructions,
                          global_instructions_found=has_instructions(instruction, set()),
                          session_id_available=bool(os.environ.get(SESSION_ENV[args.source], '').strip()),
                          discoverable_source_records=source_records, discovery=counts), indent=2))
    return 2 if write_error else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    begin = commands.add_parser('start', help='register criteria and an acceptance command before work')
    begin.add_argument('--repo', type=Path, required=True)
    begin.add_argument('--workspace', type=Path, help='ancestor workspace storing records (default: repo)')
    begin.add_argument('--source', choices=('codex', 'claude'), required=True)
    begin.add_argument('--model', required=True)
    begin.add_argument('--reasoning-effort', '--effort', default='unknown',
                       help='actual effort for this run, or unknown when unavailable')
    begin.add_argument('--harness-version', default='unknown')
    begin.add_argument('--criteria', required=True)
    begin.add_argument('--criteria-version')
    begin.add_argument('--criteria-author', default='unknown')
    begin.add_argument('--criteria-review-source', choices=('human', 'independent_model', 'template', 'self', 'unknown'))
    begin.add_argument('--criteria-reviewer', default='unknown')
    begin.add_argument('--criteria-review-ref', default='unknown')
    begin.add_argument('--session-id', action='append', default=[], help='override the session environment; repeat for multi-session work')
    begin.add_argument('--observe-file', action='append', default=[], metavar='PATH',
                       help='fingerprint a repository-relative file at registration and acceptance; repeat for more files')
    begin.add_argument('--template', choices=tuple(TEMPLATES), help='freeze a versioned acceptance template alongside task criteria')
    begin.add_argument('--issue', help='shared issue identifier for separate attempts')
    begin.add_argument('--task-type', choices=TASK_TYPES, help='group similar deliveries in retrospectives')
    begin.add_argument('--regression-check', metavar='NAME', help='stable local name of the registered acceptance command')
    begin.add_argument('--timeout', type=float, default=300)
    begin.add_argument('check', nargs=argparse.REMAINDER, help='acceptance argv after --; no implicit shell')
    end = commands.add_parser('finish', help='execute the registered acceptance command and save evidence')
    end.add_argument('--task-dir', type=Path, required=True)
    end.add_argument('--unknown', metavar='REASON', help='close without grading when verification is unavailable')
    end.add_argument('--reason', choices=('timeout', 'interruption', 'launch_failure', 'output_limit',
                                         'evidence_missing', 'verification_unavailable'),
                     help='reason used with --unknown (default: interruption for grading, otherwise verification_unavailable)')
    audit = commands.add_parser('review', help='append a declared human review without changing the acceptance verdict')
    audit.add_argument('--task-dir', type=Path, required=True)
    audit.add_argument('--review-file', type=Path, required=True)
    event = commands.add_parser('feedback', help='attach an observed user response to the attempt')
    event.add_argument('--task-dir', type=Path, required=True)
    event.add_argument('--event-id', required=True, help='stable within this attempt; reuse for retries')
    event.add_argument('--first-delivery', choices=FIRST_DELIVERY_RESULTS)
    event.add_argument('--stage', choices=INTERVENTION_STAGES)
    event.add_argument('--type', choices=INTERVENTION_TYPES)
    event.add_argument('--minutes', type=float)
    lookup = commands.add_parser('locate', help='read-only lookup of an opaque task reference in local records')
    lookup.add_argument('--workspace', type=Path, required=True)
    selector = lookup.add_mutually_exclusive_group(required=True)
    selector.add_argument('--task-ref')
    selector.add_argument('--check-ref', help='find attempts that registered or suggested this regression check')
    selector.add_argument('--script-ref', help='resolve a repeated script reference to its local path')
    selector.add_argument('--issue')
    plan = commands.add_parser('review-plan', help='read-only seeded sample: all failed/unknown tasks plus 20% successful tasks')
    plan.add_argument('--workspace', type=Path, required=True)
    plan.add_argument('--seed', type=int, required=True, help='explicit reproducible sampling seed')
    retro = commands.add_parser('retrospective', help='summarize deliveries, human input and regression checks')
    retro.add_argument('--workspace', type=Path, default=Path.cwd())
    retro.add_argument('--day', help='local registration day, YYYY-MM-DD or today')
    retro.add_argument('--source', choices=('all', 'codex', 'claude'), default='all')
    retro.add_argument('--format', choices=('txt', 'json'), default='txt')
    health = commands.add_parser('doctor', help='check recording permissions, instructions and local evidence discovery')
    health.add_argument('--workspace', type=Path, default=Path.cwd())
    health.add_argument('--source', choices=tuple(SESSION_ENV), default='codex')
    commands.add_parser('claude-session', help='export the Claude Code SessionStart session ID to its Bash environment')
    for command_parser in (begin, lookup, plan, retro, health):
        command_parser.add_argument('--records-dir', type=Path, help='workspace-relative evidence directory (default: AGENT_LEVEL_RECORDS_DIR or .out/agent_level/tasks)')
    args = parser.parse_args(argv)
    try:
        return {'start': start, 'finish': finish, 'review': review, 'feedback': feedback, 'locate': locate,
                'review-plan': review_plan, 'retrospective': retrospective,
                'doctor': doctor, 'claude-session': claude_session}[args.action](args)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as exc:
        print(f'[error] {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
