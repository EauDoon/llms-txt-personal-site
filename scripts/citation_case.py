"""Private, operator-opened review cases for specific articles and their cited evidence."""
import json

from article import one_line
from citation_impact import resolved_member
from correction_compare import sha

SCHEMA = """
CREATE TABLE IF NOT EXISTS citation_cases (
    id TEXT PRIMARY KEY, issued INTEGER NOT NULL REFERENCES revisions(id),
    plan TEXT NOT NULL, sealed_by INTEGER REFERENCES decisions(id)
);
CREATE TABLE IF NOT EXISTS citation_actions (
    id INTEGER PRIMARY KEY, case_id TEXT NOT NULL REFERENCES citation_cases(id),
    article TEXT NOT NULL, revision INTEGER NOT NULL REFERENCES revisions(id),
    record TEXT NOT NULL, receipt TEXT NOT NULL UNIQUE,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS citation_action_item ON citation_actions(case_id, article, id);
"""


def plan_case(row, baseline, impact, files, args):
    matches = [item for item in impact['sources'] if item['source'] == args.source and item['state'] != 'unchanged']
    if len(matches) != 1:
        raise ValueError('choose an exact changed source from citation-impact')
    source = matches[0]
    plan = {'format': 'site-citation-case/1', 'issued_revision': row['id'], 'issued_manifest': row['digest'],
            'baseline_revision': baseline['id'], 'baseline_manifest': baseline['digest'], 'source': args.source,
            'before_member': source['before_member'], 'after_member': source['after_member'],
            'before_sha256': source['before_sha256'], 'after_sha256': source['after_sha256'],
            'source_state': source['state'], 'articles': {p: files[p]['sha256'] for p in source['articles']},
            'article_focus': args.article,
            'complete_local_inventory': impact['complete_local_inventory'], 'coverage': impact['coverage']}
    return plan, sha(plan)


def open_case(con, plan, identifier, expected):
    if expected is None:
        return dict(plan, case_id=identifier, status='planned')
    if expected != identifier:
        raise ValueError('case ID differs; inspect the current plan')
    existing = con.execute('SELECT * FROM citation_cases WHERE id=?', (identifier,)).fetchone()
    if existing:
        if json.loads(existing['plan']) != plan:
            raise ValueError('stored case plan differs')
        status = 'already sealed' if existing['sealed_by'] else 'already open'
    else:
        con.execute('INSERT INTO citation_cases(id, issued, plan) VALUES (?,?,?)',
                    (identifier, plan['issued_revision'], json.dumps(plan)))
        status = 'opened'
    return dict(plan, case_id=identifier, status=status)


def plan_for(case):
    plan = json.loads(case['plan'])
    if sha(plan) != case['id'] or plan['issued_revision'] != case['issued']:
        raise ValueError('stored citation case plan differs from its ID')
    return plan


def events(con, identifier, article, all_events):
    sql = 'SELECT * FROM citation_actions WHERE case_id=? AND article=? ORDER BY id'
    rows = con.execute(sql if all_events else sql + ' DESC LIMIT 1', (identifier, article))
    history = []
    for row in rows:
        record = json.loads(row['record'])
        if (sha(record) != row['receipt'] or record['case_id'] != identifier or record['article'] != article
                or record['revision'] != row['revision']):
            raise ValueError('stored citation disposition differs from its receipt')
        history.append(dict(record, receipt=row['receipt'], created=row['created']))
    return history


def current_item(con, case, plan, article, row, files, site, all_events=False):
    def file_sha(name):
        return files[name]['sha256'] if name in files else None

    member = resolved_member(files, plan['source'])
    evidence = {'site': site, 'article_sha256': file_sha(article),
                'companion_sha256': file_sha(article[:-3] + '.html'),
                'source_member': member, 'source_sha256': file_sha(member)}
    history = events(con, case['id'], article, all_events)
    last = history[-1] if history else None
    state = 'pending'
    if last:
        state = last['decision'] if last['evidence'] == evidence else 'evidence changed'
    token = sha({'case': case['id'], 'article': article, 'revision': row['id'], 'manifest': row['digest'],
                 'evidence': evidence, 'last': last['receipt'] if last else None})
    return {'article': article, 'state': state, 'evidence': evidence, 'review_token': token, 'history': history}


def status(con, case, row, files, site, all_events=False):
    plan = plan_for(case)
    items = [current_item(con, case, plan, a, row, files, site, all_events) for a in plan['articles']]
    pending = sum(i['state'] not in ('accept', 'confirm-withdrawal') for i in items)
    return {'case_id': case['id'], 'plan': plan, 'status': 'sealed' if case['sealed_by'] else 'active',
            'evaluated_revision': row['id'], 'evaluated_manifest': row['digest'], 'items': items, 'pending': pending}


def active_cases(con):
    return con.execute('SELECT * FROM citation_cases WHERE sealed_by IS NULL ORDER BY issued, id').fetchall()


def lookup(con, identifier):
    case = con.execute('SELECT * FROM citation_cases WHERE id=?', (identifier,)).fetchone()
    if case is None:
        raise ValueError('unknown citation case')
    return case


def decide(con, args, row, files, site):
    case = lookup(con, args.case_id)
    if case['sealed_by']:
        raise ValueError('citation case already sealed; inspect its history')
    plan = plan_for(case)
    if args.article not in plan['articles']:
        raise ValueError('article was not enrolled in this case')
    item = current_item(con, case, plan, args.article, row, files, site)
    evidence = item['evidence']
    operator = one_line(args.operator, 'operator', 120)
    reason = one_line(args.reason, 'reason', 1000)
    record = {'case_id': case['id'], 'article': args.article, 'revision': row['id'], 'manifest': row['digest'],
              'evidence': evidence, 'expected': args.expected, 'decision': args.disposition,
              'operator': operator, 'reason': reason}
    receipt = sha(record)
    if item['history'] and item['history'][-1]['receipt'] == receipt:
        return {'status': 'already recorded', 'receipt': receipt}
    if args.expected != item['review_token']:
        raise ValueError('stale citation review token; inspect citation-work')
    absent = evidence['article_sha256'] is None and evidence['companion_sha256'] is None
    if args.disposition == 'confirm-withdrawal' and not absent:
        raise ValueError('both public article paths must be absent to confirm withdrawal')
    if args.disposition == 'accept' and absent:
        raise ValueError('article and companion are absent; confirm withdrawal explicitly')
    con.execute('INSERT INTO citation_actions(case_id, article, revision, record, receipt) VALUES (?,?,?,?,?)',
                (case['id'], args.article, row['id'], json.dumps(record), receipt))
    return {'status': 'recorded', 'receipt': receipt, 'state': args.disposition}


def require_ready(con, row, files, site):
    for case in active_cases(con):
        case_status = status(con, case, row, files, site)
        if case_status['pending']:
            raise ValueError('citation case %s has %d unresolved article(s); inspect citation-work %d' %
                             (case['id'], case_status['pending'], row['id']))


def release_payload(con, row, identifier, files, site):
    """Project the sealed case onto an explicit allowlist of reproducible public fields."""
    case = lookup(con, identifier)
    if case['sealed_by'] is None:
        raise ValueError('citation case is still open; finish the review and approve the release')
    closed = con.execute('SELECT revision FROM decisions WHERE id=? AND decision=?',
                         (case['sealed_by'], 'approve')).fetchone()
    if closed is None or closed['revision'] != row['id']:
        raise ValueError('supply the exact revision that sealed this citation case')
    latest_decision = con.execute('SELECT decision FROM decisions WHERE revision=? ORDER BY id DESC LIMIT 1',
                                  (row['id'],)).fetchone()
    if latest_decision['decision'] != 'approve':
        raise ValueError('the closing revision now has a request for changes')
    detail = status(con, case, row, files, site, all_events=True)
    if detail['pending']:
        raise ValueError('stored case dispositions do not match the sealed release')
    plan = detail['plan']
    items = []
    for item in detail['items']:
        evidence = item['evidence']
        items.append({'article': item['article'], 'disposition': item['state'],
                      'article_sha256': evidence['article_sha256'], 'companion_sha256': evidence['companion_sha256'],
                      'source_member': evidence['source_member'], 'source_sha256': evidence['source_sha256']})
    return {'format': 'site-citation-release/1', 'case_id': identifier, 'baseline_manifest': plan['baseline_manifest'],
            'issued_manifest': plan['issued_manifest'], 'release_manifest': row['digest'], 'site': site,
            'source': plan['source'], 'items': sorted(items, key=lambda item: item['article'])}
