"""Operator-owned state for offline review requests, replies and finding dispositions."""
import json
import uuid

from article import one_line
from correction_compare import sha
from editorial_diff import editorial_report
from publication_evidence import DIGEST, write_dossier
from review_reply import load_response, make_anchors, validate_anchors

SCHEMA = """
CREATE TABLE IF NOT EXISTS review_requests (
    digest TEXT PRIMARY KEY, revision INTEGER NOT NULL REFERENCES revisions(id),
    baseline INTEGER REFERENCES revisions(id), focus TEXT, epoch INTEGER NOT NULL,
    anchors TEXT NOT NULL, replaced_by TEXT REFERENCES review_requests(digest),
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS review_request_revision ON review_requests(revision);
CREATE TABLE IF NOT EXISTS review_responses (
    digest TEXT PRIMARY KEY, request TEXT NOT NULL UNIQUE REFERENCES review_requests(digest),
    received TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS review_findings (
    id INTEGER PRIMARY KEY, response TEXT NOT NULL REFERENCES review_responses(digest),
    anchor TEXT NOT NULL, severity TEXT NOT NULL, message TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS review_finding_response ON review_findings(response);
CREATE TABLE IF NOT EXISTS review_dispositions (
    finding INTEGER PRIMARY KEY REFERENCES review_findings(id), disposition TEXT NOT NULL,
    operator TEXT NOT NULL, reason TEXT NOT NULL, evaluated_revision INTEGER NOT NULL REFERENCES revisions(id),
    resolved TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS review_corrections (
    finding INTEGER PRIMARY KEY REFERENCES review_dispositions(finding),
    proof TEXT NOT NULL
);
"""


def epoch(con, number):
    return con.execute('SELECT COALESCE(MAX(id),0) FROM decisions WHERE revision=?', (number,)).fetchone()[0]


def registered(con, digest, number):
    if not DIGEST.fullmatch(digest):
        raise ValueError('expected the issued dossier SHA-256')
    row = con.execute('SELECT * FROM review_requests WHERE digest=? AND revision=?', (digest, number)).fetchone()
    if row is None:
        raise ValueError('unknown dossier for this revision; use a registered --replyable dossier')
    return row


def request_state(con, row, current):
    if con.execute('SELECT 1 FROM review_responses WHERE request=?', (row['digest'],)).fetchone():
        return 'answered'
    if row['replaced_by']:
        return 'replaced'
    if row['revision'] != current:
        return 'superseded'
    if epoch(con, row['revision']) != row['epoch']:
        return 'decision changed'
    return 'open'


def issue(con, current, target, receipt, report, focus, replaces):
    number = receipt['candidate']['revision']
    if number != current or receipt['decisions']['latest'] == 'approve':
        raise ValueError('a replyable dossier requires a current revision awaiting a decision')
    if replaces:
        prior = registered(con, replaces, number)
        if request_state(con, prior, current) != 'open':
            raise ValueError('only an open request can be replaced')
    anchors = make_anchors(report['editorial'])
    result = write_dossier(target, receipt, report, focus, request_id=uuid.uuid4().hex, anchors=anchors)
    digest = result['receipt_sha256']
    con.execute('INSERT INTO review_requests(digest, revision, baseline, focus, epoch, anchors) '
                'VALUES (?, ?, ?, ?, ?, ?)', (digest, number, report['base'] or None, focus, epoch(con, number),
                                               json.dumps(anchors, separators=(',', ':'))))
    if replaces:
        con.execute('UPDATE review_requests SET replaced_by=? WHERE digest=?', (digest, replaces))
    return dict(result, replyable=True, anchors=len(anchors))


def ingest(con, args, row, current, frozen):
    reply = load_response(args.response, args.expected_id)
    req = registered(con, args.request, row['id'])
    if (reply['dossier_sha256'] != req['digest'] or reply['revision'] != row['id']
            or reply['manifest_sha256'] != row['digest']):
        raise ValueError('response does not match the selected dossier and revision')
    existing = con.execute('SELECT digest FROM review_responses WHERE request=?', (req['digest'],)).fetchone()
    if existing:
        if existing['digest'] == args.expected_id:
            return {'status': 'already received', 'request': req['digest'], 'response': args.expected_id}
        raise ValueError('request already answered by a different response')
    state = request_state(con, req, current)
    if state != 'open':
        raise ValueError('request is ' + state)

    before, base_dir = frozen(req['baseline'])
    files, directory = frozen(row['id'])
    actual = make_anchors(editorial_report(base_dir, before, directory, files, req['focus']))
    issued = validate_anchors(json.loads(req['anchors']))
    if actual != issued:
        raise ValueError('issued anchors differ from the frozen review; restore the revision or issue a fresh request')
    known = {anchor['id'] for anchor in issued}
    if any(finding['anchor_id'] not in known for finding in reply['findings']):
        raise ValueError('response references an anchor outside the issued dossier')
    con.execute('INSERT INTO review_responses(digest, request) VALUES (?, ?)', (args.expected_id, req['digest']))
    found = []
    for item in reply['findings']:
        inserted = con.execute('INSERT INTO review_findings(response, anchor, severity, message) VALUES (?,?,?,?)',
                               (args.expected_id, item['anchor_id'], item['severity'], item['message']))
        found.append(inserted.lastrowid)
    return {'status': 'received', 'request': req['digest'], 'response': args.expected_id, 'findings': found}


def blockers(con):
    return [dict(row) for row in con.execute(
        "SELECT f.id, q.revision FROM review_findings f JOIN review_responses r ON r.digest=f.response "
        "JOIN review_requests q ON q.digest=r.request LEFT JOIN review_dispositions d ON d.finding=f.id "
        "WHERE f.severity='blocking' AND d.finding IS NULL ORDER BY f.id")]


def require_dispositions(con):
    open_items = blockers(con)
    if open_items:
        first = open_items[0]
        raise ValueError('resolve %d blocking finding(s) before publication; first is finding %d on revision %d' %
                         (len(open_items), first['id'], first['revision']))


def proof_for(con, finding):
    row = con.execute('SELECT proof FROM review_corrections WHERE finding=?', (finding,)).fetchone()
    if row is None:
        return None
    proof = json.loads(row['proof'])
    if not isinstance(proof, dict):
        raise ValueError('invalid stored correction evidence')
    digest = proof.pop('proof_sha256', None)
    if digest != sha(proof) or proof.get('finding') != finding or proof.get('status') != 'substituted':
        raise ValueError('stored correction evidence does not match its digest')
    return dict(proof, proof_sha256=digest)


def evidence_summary(con, files):
    totals = {'operator_judgments': 0, 'substitutions_on_current_file_bytes': 0, 'historical_substitutions_only': 0}
    for row in con.execute('SELECT finding, disposition FROM review_dispositions ORDER BY finding'):
        if row['disposition'] != 'corrected':
            totals['operator_judgments'] += 1
            continue
        proof = proof_for(con, row['finding'])
        if proof is None:
            raise ValueError('missing stored correction evidence')
        current = files.get(proof['path'])
        if current and current['sha256'] == proof['evaluated_file_sha256']:
            totals['substitutions_on_current_file_bytes'] += 1
        else:
            totals['historical_substitutions_only'] += 1
    return totals


def resolve(con, args, current, proof=None):
    row = con.execute(
        'SELECT q.revision FROM review_findings f JOIN review_responses r ON r.digest=f.response '
        'JOIN review_requests q ON q.digest=r.request WHERE f.id=?', (args.finding,)).fetchone()
    if row is None or row['revision'] != args.revision:
        raise ValueError('unknown finding on this revision')
    prior = con.execute('SELECT disposition, operator, reason, evaluated_revision FROM review_dispositions '
                        'WHERE finding=?', (args.finding,)).fetchone()
    operator = one_line(args.operator, 'operator', 120)
    reason = one_line(args.reason, 'reason', 1000)
    basis = 'verified_text_substitution' if proof else 'operator_judgment'
    if prior:
        stored = proof_for(con, args.finding)
        if proof and (not stored or stored['proof_sha256'] != proof['proof_sha256']):
            raise ValueError('finding already has a different recorded disposition or proof')
        if tuple(prior) == (args.disposition, operator, reason, args.on):
            return {'status': 'already resolved', 'finding': args.finding, 'evaluated_revision': prior['evaluated_revision'], 'basis': basis}
        raise ValueError('finding already has a recorded disposition')
    if args.on != current:
        raise ValueError('disposition requires the current evaluated revision')
    con.execute('INSERT INTO review_dispositions(finding, disposition, operator, reason, evaluated_revision) '
                'VALUES (?, ?, ?, ?, ?)', (args.finding, args.disposition, operator, reason, current))
    if proof:
        con.execute('INSERT INTO review_corrections(finding, proof) VALUES (?, ?)', (args.finding, json.dumps(proof)))
    return {'status': 'resolved', 'finding': args.finding, 'disposition': args.disposition,
            'evaluated_revision': current, 'basis': basis}


def feedback(con, number, current):
    requests = []
    for row in con.execute('SELECT * FROM review_requests WHERE revision=? ORDER BY rowid', (number,)):
        anchors = {a['id']: a for a in validate_anchors(json.loads(row['anchors']))}
        response = con.execute('SELECT digest, received FROM review_responses WHERE request=?', (row['digest'],)).fetchone()
        findings = []
        if response:
            for finding in con.execute('SELECT * FROM review_findings WHERE response=? ORDER BY id', (response['digest'],)):
                disposition = con.execute('SELECT disposition, operator, reason, evaluated_revision, resolved '
                                          'FROM review_dispositions WHERE finding=?', (finding['id'],)).fetchone()
                if disposition:
                    disposition = dict(disposition)
                    disposition['basis'] = ('verified_text_substitution' if disposition['disposition'] == 'corrected'
                                            else 'operator_judgment')
                    if disposition['disposition'] == 'corrected':
                        disposition['evidence'] = proof_for(con, finding['id'])
                        if disposition['evidence'] is None:
                            raise ValueError('missing stored correction evidence')
                findings.append({'id': finding['id'], 'severity': finding['severity'], 'message': finding['message'],
                                 'anchor': anchors[finding['anchor']], 'disposition': dict(disposition) if disposition else None})
        requests.append({'request_sha256': row['digest'], 'created': row['created'], 'state': request_state(con, row, current),
                         'baseline': row['baseline'] or 0, 'focus': row['focus'], 'replaced_by': row['replaced_by'],
                         'response': dict(response) if response else None, 'findings': findings})
    return {'revision': number, 'requests': requests, 'open_blockers': blockers(con)}
