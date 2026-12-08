"""First-delivery feedback and reuse of registered regression checks."""
import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from .logs import _shell_segments


def registered_scripts(command, repo):
    if not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command):
        return set()
    if not isinstance(repo, str) or not PurePosixPath(repo).is_absolute():
        return set()
    shell = PurePosixPath(command[0]).name in ('sh', 'bash', 'zsh')
    segments = [command]
    if shell and len(command) >= 3 and command[1] in ('-c', '-lc'):
        try:
            segments = list(_shell_segments(command[2]))
        except ValueError:
            return set()
        if any(tokens[0] in ('cd', 'pushd', 'popd', 'eval') for tokens in segments):
            return set()
    paths = set()
    for tokens in segments:
        name = PurePosixPath(tokens[0]).name
        if re.fullmatch(r'python(?:[0-9.]+)?', name) or name in ('sh', 'bash', 'zsh'):
            args = iter(tokens[1:])
            script = next((arg for arg in args if arg not in ('-I', '-u', '-B', '--')), '')
        else:
            script = tokens[0] if '/' in tokens[0] else ''
        if not script or script.startswith('-') or any(c in script for c in '$`*?[]~'):
            continue
        path = PurePosixPath(script)
        if path.is_absolute():
            if not path.is_relative_to(repo):
                continue
            path = path.relative_to(repo)
        if '..' not in path.parts and path.suffix in ('.py', '.sh', '.bash', '.zsh'):
            paths.add(str(path))
    return paths


def summarize_deliveries(tasks, dates):
    deliveries = defaultdict(Counter)
    inputs = defaultdict(Counter)
    checks = defaultdict(Counter)
    scripts = Counter()
    check_history = defaultdict(list)
    rework_after_pass = []
    attempts = reviewed = staged_attempts = 0
    for task in tasks:
        for trial in task['trials']:
            delivery = trial.get('delivery')
            if delivery is None:
                continue
            attempts += 1
            started_at, reviewed_at = dates[trial['trial_ref']]
            group = task['group_id'], delivery['task_type']
            row = deliveries[group]
            row['attempts'] += 1
            count = delivery['intervention_count']
            if count is not None:
                row['counts_recorded'] += 1
                row['intervention_count'] += count
            verdict = delivery['first_delivery']
            if verdict:
                reviewed += 1
                row[verdict] += 1
                if trial['status'] == 'success' and verdict == 'needs_rework':
                    row['passed_needs_rework'] += 1
                    rework_after_pass.append(dict(task_ref=task['task_ref'], trial_ref=trial['trial_ref'],
                                                  group_id=task['group_id'], task_type=delivery['task_type']))
            scripts.update(delivery.get('script_refs', []))
            check_ref = delivery['check_ref']
            if check_ref:
                checks[check_ref][trial['status']] += 1
                if started_at:
                    check_history[check_ref].append((started_at, 'registration', task['task_ref']))
            staged_attempts += int(any(item['stage'] != 'unknown' for item in delivery['interventions']))
            suggestions = set()
            for item in delivery['interventions']:
                if item['suggested_check_ref']:
                    suggestions.add(item['suggested_check_ref'])
                cost = inputs[group + (item['stage'], item['type'])]
                cost['count'] += item['count']
                if item['minutes'] is not None:
                    cost['timed_count'] += item['count']
                    cost['minutes'] += item['minutes']
            for reference in suggestions:
                checks[reference]['suggested_attempts'] += 1
                if reviewed_at:
                    check_history[reference].append((reviewed_at, 'suggestion', task['task_ref']))

    for reference, events in check_history.items():
        suggested_on = set()
        # Registrations sort first on equal timestamps; a tie cannot establish later reuse.
        for _, kind, task_ref in sorted(events):
            if kind == 'suggestion':
                suggested_on.add(task_ref)
            elif len(suggested_on) > 1 or (suggested_on and task_ref not in suggested_on):
                checks[reference]['later_registrations'] += 1

    return dict(
        attempts=attempts, first_delivery_recorded=reviewed,
        staged_attempts=staged_attempts, timed_interventions=sum(row['timed_count'] for row in inputs.values()),
        repeated_scripts=[dict(script_ref=ref, attempts=count) for ref, count in sorted(scripts.items())
                          if count > 1],
        rework_after_pass=sorted(rework_after_pass, key=lambda item: item['trial_ref']),
        groups=[dict(group_id=group_id, task_type=task_type, attempts=row['attempts'],
                     usable=row['usable'], needs_rework=row['needs_rework'],
                     unknown=row['attempts'] - row['usable'] - row['needs_rework'],
                     counts_recorded=row['counts_recorded'], intervention_count=row.get('intervention_count'),
                     passed_needs_rework=row['passed_needs_rework'])
                for (group_id, task_type), row in sorted(deliveries.items())],
        interventions=[dict(group_id=group_id, task_type=task_type, stage=stage, type=kind,
                            count=row['count'], timed_count=row['timed_count'],
                            recorded_minutes=row.get('minutes'))
                       for (group_id, task_type, stage, kind), row in sorted(inputs.items())],
        checks=[dict(check_ref=ref, suggested_attempts=row['suggested_attempts'], later_registrations=row['later_registrations'],
                     passed=row['success'], failed=row['failure'], unknown=row['unknown'])
                for ref, row in sorted(checks.items())])


def delivery_tables(summary):
    yield ('First delivery by task type',
           ('Group', 'Task type', 'Attempts', 'Usable', 'Needs rework', 'Unknown', 'Passed but needed rework',
            'Attempts with input counts', 'Recorded interventions'),
           [(r['group_id'], r['task_type'], r['attempts'], r['usable'], r['needs_rework'],
             r['unknown'], r['passed_needs_rework'], r['counts_recorded'], r['intervention_count'])
            for r in summary['groups']])
    yield ('Human input by stage',
           ('Group', 'Task type', 'Stage', 'Intervention', 'Count', 'Count with timing', 'Recorded minutes'),
           [(r['group_id'], r['task_type'], r['stage'], r['type'], r['count'],
             r['timed_count'], r['recorded_minutes']) for r in summary['interventions']])
    yield ('Reusable regression checks',
           ('Check reference', 'Suggested on attempts', 'Registered after suggestion', 'Passed', 'Failed', 'Unknown'),
           [(r['check_ref'], r['suggested_attempts'], r['later_registrations'], r['passed'], r['failed'], r['unknown'])
            for r in summary['checks']])
    yield ('Repeated scripts in registered commands', ('Script reference', 'Attempts'),
           [(r['script_ref'], r['attempts']) for r in summary.get('repeated_scripts', [])])
    yield ('Passed checks with first-delivery rework',
           ('Group', 'Task type', 'Task reference', 'Trial reference'),
           [(r['group_id'], r['task_type'], r['task_ref'], r['trial_ref']) for r in summary['rework_after_pass']])


def intervention_coverage(summary):
    return dict(staged=summary.get('staged_attempts', 0), total=summary['attempts'],
                timed=summary.get('timed_interventions', 0))


INTERVENTION_COVERAGE = 'Intervention stage recorded for {staged}/{total} attempts. Interventions with recorded minutes: {timed}.'


def delivery_text(summary, markdown=False):
    lines = [f"First delivery recorded for {summary['first_delivery_recorded']}/{summary['attempts']} daily attempts."]
    lines.append(INTERVENTION_COVERAGE.format(**intervention_coverage(summary)))
    for title, headers, rows in delivery_tables(summary):
        if not rows:
            continue
        lines.extend(['', title, '', ' | '.join(headers)])
        if markdown:
            lines.append(' | '.join('---' for _ in headers))
        lines.extend(' | '.join('Unknown' if v is None else str(v) for v in row) for row in rows)
    return '\n'.join(lines)
