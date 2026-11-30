"""Review previously blocking corrections against the current frozen release."""
import json
import unicodedata
from types import SimpleNamespace

from article import one_line
from correction_compare import comparison, sha
from editorial_diff import frozen_lines
from review_intake import blockers, epoch, proof_for

SCHEMA = """
CREATE TABLE IF NOT EXISTS release_clearances (
    revision INTEGER NOT NULL REFERENCES revisions(id),
    finding INTEGER NOT NULL REFERENCES review_corrections(finding),
    record TEXT NOT NULL, checksum TEXT NOT NULL,
    recorded TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(revision, finding)
);
"""


def saved(con, revision, finding, manifest, prior, current_file):
    row = con.execute('SELECT record, checksum, recorded FROM release_clearances WHERE revision=? AND finding=?',
                      (revision, finding)).fetchone()
    if row is None:
        return None
    record = json.loads(row['record'])
    if (not isinstance(record, dict) or sha(record) != row['checksum']
            or record['revision'] != revision or record['finding'] != finding
            or record['manifest'] != manifest or record['prior_proof'] != prior
            or record['file_sha256'] != current_file or record['mode'] not in ('revalidate', 'exception')):
        raise ValueError('stored release clearance does not match the finding and frozen revision')
    return dict(record, clearance_sha256=row['checksum'], recorded=row['recorded'])


def review(con, row, files):
    evidence = {'operator_judgments': 0, 'substitutions_on_current_file_bytes': 0, 'historical_substitutions_only': 0}
    counts = {'pending': 0, 'revalidated': 0, 'exceptions': 0}
    items = []
    rows = con.execute('SELECT finding, disposition, severity FROM review_dispositions '
                       'JOIN review_findings ON id=finding WHERE evaluated_revision<=? ORDER BY finding', (row['id'],))
    for finding, disposition, severity in rows:
        if disposition != 'corrected':
            evidence['operator_judgments'] += 1
            continue
        proof = proof_for(con, finding)
        if proof is None:
            raise ValueError('missing stored correction evidence')
        file = files.get(proof['path'])
        file_sha = file['sha256'] if file else None
        if file_sha == proof['evaluated_file_sha256']:
            evidence['substitutions_on_current_file_bytes'] += 1
            continue
        evidence['historical_substitutions_only'] += 1
        if severity != 'blocking':
            continue
        prior = proof['proof_sha256']
        clearance = saved(con, row['id'], finding, row['digest'], prior, file_sha)
        state = 'pending'
        if clearance:
            if clearance['mode'] == 'revalidate':
                state = 'revalidated'
                evidence['historical_substitutions_only'] -= 1
                evidence['substitutions_on_current_file_bytes'] += 1
            else:
                state = 'exceptions'
        counts[state] += 1
        items.append({'finding': finding, 'path': proof['path'], 'issued_revision': proof['issued_revision'],
                      'original_correction_revision': proof['evaluated_revision'], 'prior_proof': prior,
                      'challenged_words': proof['quote'], 'original_lines': [proof['before']['start'], proof['before']['end']],
                      'verified_replacement': proof['after']['lines'], 'current_file_sha256': file_sha,
                      'state': state, 'clearance': clearance})
    latest = con.execute('SELECT id, decision FROM decisions WHERE revision=? ORDER BY id DESC LIMIT 1',
                         (row['id'],)).fetchone()
    approval = latest['decision'] if latest else 'undecided'
    if approval == 'approve' and any(i['clearance'] and i['clearance']['decision_epoch'] >= latest['id']
                                     for i in items):
        approval = 'approval predates clearance'
    return {'revision': row['id'], 'digest': row['digest'], 'finding_evidence': evidence,
            'release_clearances': counts, 'findings': items, 'approval': approval,
            'open_blockers': [b for b in blockers(con) if b['revision'] <= row['id']]}


def require_clearances(report, exporting=False):
    for item in report['findings']:
        clearance = item['clearance']
        if not clearance:
            raise ValueError('finding %d needs release clearance; inspect release-review %d' %
                             (item['finding'], report['revision']))
    if exporting and report['approval'] == 'approval predates clearance':
        raise ValueError('record a fresh operator approval after release clearance')


def same_replacement(prior, fresh, frozen):
    """Locate the unique recorded passage at a surviving boundary of the substitution."""
    def text(line):
        return ' '.join(unicodedata.normalize('NFC', line).split())

    def page(proof):
        _, files, directory = frozen(proof['evaluated_revision'])
        lines = frozen_lines(directory, files[proof['path']], proof['representation'] == 'html-text')
        return [text(line) for line in lines]

    previous, current = page(prior), page(fresh)
    passage = [text(line) for line in prior['after']['lines']]
    length = len(passage)

    def positions(lines):
        return [i for i in range(len(lines) - length + 1) if lines[i:i + length] == passage]

    old = prior['after']['start'] - 1
    matches = positions(current)
    if positions(previous) != [old] or len(matches) != 1:
        return False
    new = matches[0]
    start, end = fresh['after']['start'] - 1, fresh['after']['end']
    if not start <= new <= end - length:
        return False
    # Diff hunks can include a newly appended paragraph. Keep the matching edge
    # pinned to a unique contextual line. A copy outside the aligned edit, or
    # inside it without that neighboring boundary, cannot revalidate the proof.
    for at_edge, old_side, new_side in (
            (new == start, reversed(previous[:old]), reversed(current[:new])),
            (new + length == end, iter(previous[old + length:]), iter(current[new + length:]))):
        if at_edge:
            neighbor = next((line for line in old_side if line), None)
            current_neighbor = next((line for line in new_side if line), None)
            if neighbor and neighbor == current_neighbor and previous.count(neighbor) == current.count(neighbor) == 1:
                return True
    return False


def record(con, args, report, frozen):
    if args.digest != report['digest']:
        raise ValueError('release digest does not match candidate')
    item = next((item for item in report['findings'] if item['finding'] == args.finding), None)
    if item is None:
        raise ValueError('no historical blocking correction requires clearance for this finding')
    if args.prior_proof != item['prior_proof']:
        raise ValueError('supply the original proof SHA-256 from release-review')
    operator = one_line(args.operator, 'operator', 120)
    reason = one_line(args.reason, 'reason', 1000)
    existing = item['clearance']
    if existing:
        if (args.mode, operator, reason) == (existing['mode'], existing['operator'], existing['reason']):
            return {'status': 'already cleared', 'clearance': existing}
        raise ValueError('finding already has a different clearance for this revision')
    result = {'revision': args.revision, 'manifest': args.digest, 'finding': args.finding,
              'prior_proof': args.prior_proof, 'file_sha256': item['current_file_sha256'],
              'mode': args.mode, 'operator': operator, 'reason': reason,
              'decision_epoch': epoch(con, args.revision), 'comparison': None}
    if args.mode == 'revalidate':
        proof = proof_for(con, args.finding)
        selection = proof['before']
        criteria = SimpleNamespace(finding=args.finding, revision=proof['issued_revision'], on=args.revision,
                                   digest=args.digest, lines='%d:%d' % (selection['start'], selection['end']),
                                   quote=proof['quote'])
        fresh = comparison(con, criteria, frozen)
        if fresh['status'] != 'substituted':
            raise ValueError('cannot revalidate original substitution: ' + fresh['status'])
        if not same_replacement(proof, fresh, frozen):
            raise ValueError('corrected passage differs from the previously verified replacement')
        result['comparison'] = fresh
    con.execute('INSERT INTO release_clearances(revision, finding, record, checksum) VALUES (?,?,?,?)',
                (args.revision, args.finding, json.dumps(result), sha(result)))
    receipt = saved(con, args.revision, args.finding, args.digest, args.prior_proof, item['current_file_sha256'])
    return {'status': 'cleared', 'clearance': receipt}
