"""First-delivery feedback and reuse of registered regression checks."""
from collections import Counter, defaultdict


def summarize_deliveries(tasks, dates):
    deliveries = defaultdict(Counter)
    inputs = defaultdict(Counter)
    checks = defaultdict(Counter)
    check_history = defaultdict(list)
    rework_after_pass = []
    attempts = reviewed = 0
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
            check_ref = delivery['check_ref']
            if check_ref:
                checks[check_ref][trial['status']] += 1
                if started_at:
                    check_history[check_ref].append((started_at, 'registration', task['task_ref']))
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
    yield ('Passed checks with first-delivery rework',
           ('Group', 'Task type', 'Task reference', 'Trial reference'),
           [(r['group_id'], r['task_type'], r['task_ref'], r['trial_ref']) for r in summary['rework_after_pass']])


def delivery_text(summary, markdown=False):
    lines = [f"First delivery recorded for {summary['first_delivery_recorded']}/{summary['attempts']} daily attempts."]
    for title, headers, rows in delivery_tables(summary):
        if not rows:
            continue
        lines.extend(['', title, '', ' | '.join(headers)])
        if markdown:
            lines.append(' | '.join('---' for _ in headers))
        lines.extend(' | '.join('Unknown' if v is None else str(v) for v in row) for row in rows)
    return '\n'.join(lines)
