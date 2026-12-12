"""Stage, inspect, review and package immutable local publication candidates."""
import argparse
import contextlib
import hashlib
import io
import json
import mimetypes
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from article import one_line
from build import ROOT, build_site_staged, is_link_like, json_block, load_config, paths_overlap, template_files
from build_inventory import MAX_FILE_BYTES, MAX_TOTAL_BYTES
from console_output import configure, dump_json
import correction_compare
import review_intake
import release_clearance
import article_rescue
import citation_impact
import citation_case
from editorial_diff import editorial_report
from publication_bundle import check_location, create_bundle, restore_bundle
from publication_evidence import FORMAT, change_counts, print_review, write_dossier, write_receipt
from publishing import article_metadata, article_status, review_articles
from review_build import snapshot, validate_candidate
from version import __version__

LOCAL = '.publication-local'
DIGEST = re.compile(r'[0-9a-f]{64}')
SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY, digest TEXT NOT NULL, recipe TEXT NOT NULL,
    warnings TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY, revision INTEGER NOT NULL REFERENCES revisions(id),
    decision TEXT NOT NULL, reviewer TEXT NOT NULL, reason TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def real_directory(path):
    if not path.is_dir() or is_link_like(path):
        raise ValueError('expected a real directory at ' + str(path))
    return path


@contextlib.contextmanager
def session(repo):
    local = repo / LOCAL
    local.mkdir(mode=0o700, exist_ok=True)
    real_directory(local)
    objects = local / 'candidates'
    objects.mkdir(exist_ok=True)
    real_directory(objects)
    db = local / 'history.sqlite3'
    for path in local.glob(db.name + '*'):
        try:
            if is_link_like(path) or not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('invalid local history file')
        except FileNotFoundError:
            # A concurrent SQLite writer can finish after glob listed its journal.
            if path.name != db.name + '-journal':
                raise
    with contextlib.closing(sqlite3.connect(db, timeout=30)) as con:
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
        con.executescript(SCHEMA + review_intake.SCHEMA + release_clearance.SCHEMA + citation_case.SCHEMA)
        with con:
            con.execute('BEGIN IMMEDIATE')
            yield con, objects


def selection(previous, promote, withdraw, reset):
    result = previous.copy()
    seen = set()
    for slugs, status in ((promote, 'published'), (withdraw, 'draft'), (reset, None)):
        for slug in slugs:
            if len(slug) > 80 or not SLUG.fullmatch(slug):
                raise ValueError('invalid article slug: ' + slug)
            if slug in seen:
                raise ValueError('conflicting or repeated selection: ' + slug)
            seen.add(slug)
            if status is None:
                if slug not in result:
                    raise ValueError('no staged override to reset: ' + slug)
                del result[slug]
            else:
                result[slug] = status
    return result


def set_status(path, status):
    if not path.is_file():
        raise ValueError('selected article missing: writing/' + path.name)
    source = path.read_bytes().decode('utf-8-sig')
    article_metadata(source)  # Reject malformed original metadata before editing.
    source = article_status(source, status)
    with path.open('w', encoding='utf-8', newline='') as stream:
        stream.write(source)


def build_selection(repo, recipe, work, cfg, *, recovered=None):
    template = work / 'template'
    template.mkdir()
    used = 0
    authored_paths = set()
    for src, relative in template_files(repo / 'template'):
        authored_paths.add(Path(relative).as_posix())
        target = template / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(src, 'rb') as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
        used += len(data)
        if len(data) > MAX_FILE_BYTES or used > MAX_TOTAL_BYTES:
            raise ValueError('source changed beyond the build budget')
        target.write_bytes(data)
    if recovered is not None:
        name, data = recovered
        target = template / name
        if name in authored_paths:
            if target.read_bytes() != data:
                raise ValueError('destination changed during recovery preview')
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            authored_paths.add(name)
    for slug, status in recipe.items():
        source_name = 'writing/' + slug + '.md'
        if source_name not in authored_paths:
            raise ValueError('selected article missing with this spelling: ' + source_name)
        set_status(template / source_name, status)
    review = review_articles(template, cfg)
    selected = {'writing/' + slug + '.md' for slug, status in recipe.items() if status == 'published'}
    issues = ['%s: %s' % (article['path'], issue) for article in review['articles']
              if article['path'] in selected for issue in article['errors'] + article['warnings']]
    if issues:
        raise ValueError('selected articles need editorial work:\n' + '\n'.join(issues))
    output = work / 'site'
    with contextlib.redirect_stdout(io.StringIO()):
        build_site_staged(str(template), str(output), dict(cfg, **json_block(cfg)))
    gate = validate_candidate(output, cfg, work)
    digest = hashlib.sha256((output / 'content-manifest.json').read_bytes()).hexdigest()
    return output, digest, gate['warnings']


def revision(con, number):
    row = con.execute('SELECT * FROM revisions WHERE id=?', (number,)).fetchone()
    if row is None:
        raise ValueError('unknown revision: ' + str(number))
    return row


def current(con):
    return con.execute('SELECT * FROM revisions ORDER BY id DESC LIMIT 1').fetchone()


def checked_files(objects, digest):
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise ValueError('invalid candidate digest')
    directory = real_directory(objects / digest)
    files = snapshot(directory)
    manifest = files.get('content-manifest.json')
    if not manifest or manifest['sha256'] != digest:
        raise ValueError('frozen candidate manifest changed')
    recorded = json.loads((directory / 'content-manifest.json').read_text(encoding='utf-8'))
    actual = [files[k] for k in sorted(files) if k != 'content-manifest.json']
    if sorted(recorded['files'], key=lambda item: item['path']) != actual:
        raise ValueError('frozen candidate files changed')
    return files


def stage(repo, con, objects, args):
    previous = current(con)
    recipe = selection(json.loads(previous['recipe']) if previous else {},
                       args.promote, args.withdraw, args.reset)
    with tempfile.TemporaryDirectory(dir=objects.parent, prefix='build-') as tmp:
        output, digest, warnings = build_selection(repo, recipe, Path(tmp), load_config())
        target = objects / digest
        if os.path.lexists(target):
            checked_files(objects, digest)
        else:
            output.rename(target)
        if (previous and digest == previous['digest'] and json.loads(previous['recipe']) == recipe
                and json.loads(previous['warnings']) == warnings):
            return {'revision': previous['id'], 'digest': digest, 'reused': True, 'warnings': warnings}
        row = con.execute('INSERT INTO revisions(digest, recipe, warnings) VALUES (?, ?, ?)',
                          (digest, json.dumps(recipe, sort_keys=True), json.dumps(warnings)))
        return {'revision': row.lastrowid, 'digest': digest, 'reused': False, 'warnings': warnings}


def decision_history(con, number):
    return [dict(row) for row in con.execute(
        'SELECT decision, reviewer, reason, created FROM decisions WHERE revision=? ORDER BY id', (number,))]


def compare(before, after):
    return {
        'added': [after[p] for p in sorted(after.keys() - before.keys())],
        'removed': [before[p] for p in sorted(before.keys() - after.keys())],
        'changed': [{'path': p, 'before': before[p], 'after': after[p]}
                    for p in sorted(before.keys() & after.keys()) if before[p] != after[p]],
        'unchanged': sum(before[p] == after[p] for p in before.keys() & after.keys()),
    }


def safe_output(repo, path):
    repo = repo.resolve(strict=True)
    path = check_location(path)
    for name in (LOCAL, 'template', 'site', '.git', 'example', 'scripts', 'tests'):
        if paths_overlap(str(path), str(repo / name)):
            raise ValueError('choose an output away from repository sources, state and site')
    return path


def recover_revision(objects, digest, bundle):
    """Repair the local frozen copy using an independently checked publication ZIP."""
    if not DIGEST.fullmatch(digest):
        raise ValueError('invalid stored digest')
    target = objects / digest
    if os.path.lexists(target):
        real_directory(target)
    with tempfile.TemporaryDirectory(prefix='recover-', dir=objects.parent) as tmp:
        staged = Path(tmp) / 'verified'
        restore_bundle(bundle, staged, digest)
        saved = None
        if target.exists():
            try:
                checked_files(objects, digest)
                return {'digest': digest, 'status': 'already intact'}
            except (OSError, ValueError, KeyError, TypeError):
                # Preserve all original bytes for inspection, including unexpected files.
                saved = Path(tempfile.mkdtemp(prefix='quarantine-', dir=objects.parent)) / 'original'
                target.rename(saved)
        try:
            staged.rename(target)
        except OSError:
            if saved is not None and not os.path.lexists(target):
                saved.rename(target)
            raise
    return {'digest': digest, 'status': 'restored', 'quarantine': str(saved) if saved else None}


def review_pair(con, objects, row, files, args, repo):
    number = args.against if args.against is not None else row['id'] - 1
    baseline = revision(con, number) if number else None
    before = checked_files(objects, baseline['digest']) if baseline else {}
    if args.command == 'diff':
        return {'base': number, 'revision': row['id'], **compare(before, files)}
    old_warnings = json.loads(baseline['warnings']) if baseline else []
    new_warnings = json.loads(row['warnings'])
    gate = {'before': len(old_warnings), 'after': len(new_warnings), 'changed': old_warnings != new_warnings}
    changes = change_counts(before, files)
    if args.command in ('review', 'dossier'):
        base_dir = objects / baseline['digest'] if baseline else None
        report = {'base': number, 'revision': row['id'], 'gate': gate, 'changes': changes,
                'editorial': editorial_report(base_dir, before, objects / row['digest'], files, args.path)}
        if args.command == 'review':
            return report

    def side(record, warning_count):
        return {'revision': record['id'], 'manifest_sha256': record['digest'], 'warning_count': warning_count}
    counts = dict(con.execute('SELECT decision, count(*) FROM decisions WHERE revision=? GROUP BY decision',
                              (row['id'],)))
    last = con.execute('SELECT decision FROM decisions WHERE revision=? ORDER BY id DESC LIMIT 1',
                       (row['id'],)).fetchone()
    receipt = {'format': FORMAT, 'candidate': side(row, gate['after']),
               'baseline': side(baseline, gate['before']) if baseline else None,
               'changes': changes, 'gate_warnings_changed': gate['changed'],
               'decisions': {'approvals': counts.get('approve', 0),
                             'requests_for_changes': counts.get('request-changes', 0),
                             'latest': last['decision'] if last else None}}
    target = safe_output(repo, args.output)
    if args.command == 'dossier':
        if args.replaces and not args.replyable:
            raise ValueError('--replaces requires --replyable')
        if args.replyable:
            return review_intake.issue(con, current(con)['id'], target, receipt, report, args.path, args.replaces)
        return write_dossier(target, receipt, report, args.path)
    return write_receipt(target, receipt)


def operate(repo, con, objects, args):
    if args.command == 'stage':
        return stage(repo, con, objects, args)
    latest = current(con)
    if args.command == 'history':
        rows = con.execute('SELECT id, digest, recipe, created FROM revisions ORDER BY id')
        return {'revisions': [{'revision': r['id'], 'digest': r['digest'], 'created': r['created'],
                               'selection': json.loads(r['recipe']), 'superseded': r['id'] != latest['id'],
                               'decisions': decision_history(con, r['id'])} for r in rows]}
    row = revision(con, args.revision)
    digest = row['digest']
    if args.command == 'feedback':
        return review_intake.feedback(con, row['id'], latest['id'])
    if args.command == 'ingest':
        def frozen(number):
            if number is None:
                return {}, None
            sha = revision(con, number)['digest']
            return checked_files(objects, sha), objects / sha
        return review_intake.ingest(con, args, row, latest['id'], frozen)
    def inspect(number):
        manifest = revision(con, number)['digest']
        return manifest, checked_files(objects, manifest), objects / manifest

    if args.command in ('resolve', 'correction'):
        evaluated = revision(con, args.on)
        if args.digest != evaluated['digest']:
            raise ValueError('evaluated revision digest does not match')
        proof = None
        if args.command == 'correction' or args.disposition == 'corrected':
            if not args.quote or not args.lines:
                raise ValueError('text comparison requires --quote and --lines')
            proof = correction_compare.comparison(con, args, inspect)
            if args.command == 'correction':
                return proof
            if proof['status'] != 'substituted':
                raise ValueError('no verified substitution: ' + proof['status'] + ' (' + proof['reason'] + ')')
            if args.proof != proof['proof_sha256']:
                raise ValueError('supply the exact proof SHA-256 printed by correction')
        else:
            if args.lines or args.quote or args.proof:
                raise ValueError('proof options require the corrected disposition')
            checked_files(objects, evaluated['digest'])
        return review_intake.resolve(con, args, latest['id'], proof)
    if args.command == 'recover':
        return recover_revision(objects, digest, args.bundle)
    files = checked_files(objects, digest)
    if args.command == 'serve':
        if not 0 <= args.port <= 65535:
            raise ValueError('port must be in 0..65535')
        return objects / digest, files
    if args.command == 'preview':
        return {'revision': row['id'], 'digest': digest, 'directory': str(objects / digest),
                'homepage': str(objects / digest / 'index.html'), 'files': len(files),
                'warnings': json.loads(row['warnings']), 'selection': json.loads(row['recipe'])}
    if args.command in ('diff', 'review', 'evidence', 'dossier'):
        return review_pair(con, objects, row, files, args, repo)
    if args.command in ('citation-impact', 'citation-case'):
        baseline = revision(con, args.against)
        if args.command == 'citation-case' and (row['id'] != latest['id'] or baseline['id'] >= row['id']):
            raise ValueError('a citation case needs the current candidate and an earlier baseline')
        impact = citation_impact.report(objects / baseline['digest'], checked_files(objects, baseline['digest']),
                                        objects / digest, files, source=args.source, article=args.article)
        if args.command == 'citation-impact':
            return dict(impact, revision=row['id'], baseline_revision=baseline['id'])
        plan, identifier = citation_case.plan_case(row, baseline, impact, files, args)
        return citation_case.open_case(con, plan, identifier, args.open)
    if args.command == 'release-review':
        return release_clearance.review(con, row, files)

    def site_for(record):
        return json.loads((objects / record['digest'] / 'content-manifest.json').read_bytes())['site']

    if args.command == 'citation-release':
        import citation_release
        if latest['id'] == row['id'] and citation_case.active_cases(con):
            raise ValueError('a citation case is open on the current release; complete review before issuing a receipt')
        payload = citation_case.release_payload(con, row, args.case_id, files, site_for(row))
        target = safe_output(repo, args.output)
        citation_release.inspect_archives(payload, args.baseline, args.bundle)
        return citation_release.write_receipt(target, payload)

    historical_case = args.command == 'citation-work' and args.case_id
    if row['id'] != latest['id'] and not historical_case:
        raise ValueError('revision superseded; review the current candidate')

    if args.command == 'citation-work':
        if args.case_id:
            case = citation_case.lookup(con, args.case_id)
            closed = None
            if case['sealed_by']:
                closed = con.execute('SELECT id, revision, reviewer, reason, created FROM decisions WHERE id=? AND decision=?',
                                     (case['sealed_by'], 'approve')).fetchone()
                if closed is None:
                    raise ValueError('citation case closing approval is missing')
                if row['id'] not in (latest['id'], closed['revision']):
                    raise ValueError('inspect the sealed revision or the current revision')
                row = revision(con, closed['revision'])
                files = checked_files(objects, row['digest'])
            elif row['id'] != latest['id']:
                raise ValueError('inspect the current revision for an active citation case')
            detail = citation_case.status(con, case, row, files, site_for(row), all_events=True)
            detail['closing_approval'] = dict(closed) if closed else None
            if args.article:
                item = next((i for i in detail['items'] if i['article'] == args.article), None)
                if item is None:
                    raise ValueError('article was not enrolled in this case')
                plan = detail['plan']
                _, baseline_files, baseline_dir = inspect(plan['baseline_revision'])
                _, issued_files, issued_dir = inspect(plan['issued_revision'])
                directory = objects / row['digest']
                source = item['evidence']['source_member']
                detail.update(items=[item], article_focus=args.article,
                              supporting_wording=citation_impact.wording(
                                  baseline_dir, baseline_files.get(plan['before_member']), directory,
                                  files.get(source), source or plan['before_member'] or plan['source']),
                              article_wording=citation_impact.wording(
                                  issued_dir, issued_files[args.article], directory, files.get(args.article), args.article))
            return detail
        if args.article:
            raise ValueError('--article requires a case ID')
        cases = [citation_case.status(con, case, row, files, site_for(row)) for case in citation_case.active_cases(con)]
        sealed = con.execute('SELECT c.id, d.revision FROM citation_cases c JOIN decisions d ON c.sealed_by=d.id '
                             'ORDER BY d.id, c.id')
        return {'revision': row['id'], 'active': cases, 'sealed': [dict(r) for r in sealed]}
    if args.command == 'citation-decide':
        return citation_case.decide(con, args, row, files, site_for(row))
    if args.command == 'rescue-article':
        return article_rescue.rescue(repo, row, objects, files, args, build_selection)
    report = release_clearance.review(con, row, files)
    if args.command == 'clear-release':
        return release_clearance.record(con, args, report, inspect)
    summary = {key: report[key] for key in ('finding_evidence', 'release_clearances')}
    if args.command == 'decide':
        if args.digest != digest:
            raise ValueError('review digest does not match candidate')
        if args.decision == 'approve':
            review_intake.require_dispositions(con)
            release_clearance.require_clearances(report)
            citation_case.require_ready(con, row, files, site_for(row))
        reviewer = one_line(args.reviewer, 'reviewer', 120)
        reason = one_line(args.reason, 'reason', 1000)
        decision = con.execute('INSERT INTO decisions(revision, decision, reviewer, reason) VALUES (?, ?, ?, ?)',
                               (row['id'], args.decision, reviewer, reason))
        if args.decision == 'approve':
            con.execute('UPDATE citation_cases SET sealed_by=? WHERE sealed_by IS NULL', (decision.lastrowid,))
        return {'revision': row['id'], 'digest': digest, 'decision': args.decision,
                **summary}
    decisions = decision_history(con, row['id'])
    if not decisions or decisions[-1]['decision'] != 'approve':
        raise ValueError('the current candidate requires operator approval')
    review_intake.require_dispositions(con)
    release_clearance.require_clearances(report, exporting=True)
    if citation_case.active_cases(con):
        raise ValueError('citation case is open; complete its items and record a fresh operator approval')
    target = safe_output(repo, args.output)
    with tempfile.TemporaryDirectory(dir=objects.parent, prefix='recheck-') as tmp:
        output, observed, warnings = build_selection(repo, json.loads(row['recipe']), Path(tmp), load_config())
        if observed != digest or snapshot(output) != files:
            raise ValueError('public inputs changed; stage and review a new revision')
        if warnings != json.loads(row['warnings']):
            raise ValueError('gate warnings changed; stage and review a new revision')
        create_bundle(output, target, digest)
    return {'revision': row['id'], 'digest': digest, 'bundle': str(target), 'files': len(files),
            **summary}


def serve_preview(directory, files, port):
    """Serve a bounded snapshot of the reviewed bytes on this computer."""
    content = {}
    for name, record in files.items():
        path = directory / name
        with path.open('rb') as stream:
            data = stream.read(record['bytes'] + 1)
        if hashlib.sha256(data).hexdigest() != record['sha256']:
            raise ValueError('preview changed while opening ' + name)
        content[name] = data

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # Preview queries stay out of console logs.

        def serve(self, send_body):
            if self.headers.get('Host') != '127.0.0.1:%d' % self.server.server_port:
                self.send_error(403)
                return
            try:
                name = unquote(urlsplit(self.path).path, errors='strict').removeprefix('/')
            except ValueError:
                self.send_error(400)
                return
            if not name or name.endswith('/'):
                name += 'index.html'
            if name not in content:
                self.send_error(404)
                return
            body = content[name]
            self.send_response(200)
            self.send_header('Content-Type', mimetypes.guess_type(name)[0] or 'application/octet-stream')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy',
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                             "frame-ancestors 'none'; frame-src 'none'; object-src 'none'; "
                             "base-uri 'none'; form-action 'none'")
            self.end_headers()
            if send_body:
                self.wfile.write(body)

        def do_GET(self):
            self.serve(True)

        def do_HEAD(self):
            self.serve(False)

    with ThreadingHTTPServer(('127.0.0.1', port), Handler) as server:
        print('http://127.0.0.1:%d/' % server.server_port, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version='%(prog)s ' + __version__)
    commands = parser.add_subparsers(dest='command', required=True)
    staging = commands.add_parser('stage', help='build a revision, inheriting the current selection')
    for option in ('promote', 'withdraw', 'reset'):
        staging.add_argument('--' + option, action='append', default=[], metavar='SLUG')
    commands.add_parser('history', help='show revisions and operator decisions')
    for name in ('preview', 'serve', 'diff', 'review', 'evidence', 'dossier', 'recover', 'decide', 'bundle', 'ingest', 'feedback', 'resolve', 'correction', 'release-review', 'clear-release', 'rescue-article', 'citation-impact', 'citation-case', 'citation-work', 'citation-decide', 'citation-release'):
        command = commands.add_parser(name)
        command.add_argument('revision', type=int)
        if name == 'serve':
            command.add_argument('--port', type=int, default=0, help='loopback port; default selects a free port')
        elif name in ('diff', 'review', 'evidence', 'dossier'):
            command.add_argument('--against', type=int, help='baseline revision; use 0 for an empty site')
            if name == 'review':
                command.add_argument('--json', action='store_true')
                command.add_argument('--path', help='show a single exact public path')
            elif name in ('evidence', 'dossier'):
                if name == 'dossier':
                    command.add_argument('--path', help='share excerpts for one exact public path')
                    command.add_argument('--replyable', action='store_true', help='register a one-response review request')
                    command.add_argument('--replaces', metavar='DOSSIER_SHA256', help='close a prior open request on this revision')
                command.add_argument('output', type=Path)
        elif name == 'ingest':
            command.add_argument('response', type=Path)
            command.add_argument('--request', required=True, help='expected locally issued dossier SHA-256')
            command.add_argument('--expected-id', required=True, help='separately supplied response SHA-256')
        elif name in ('resolve', 'correction'):
            command.add_argument('finding', type=int)
            command.add_argument('--on', required=True, type=int, help='evaluated revision')
            command.add_argument('--digest', required=True, help='evaluated revision manifest SHA-256')
            command.add_argument('--lines', required=name == 'correction', help='inclusive anchor lines, e.g. 25:25')
            command.add_argument('--quote', required=name == 'correction', help='challenged words within the chosen lines')
            if name == 'resolve':
                command.add_argument('disposition', choices=('addressed', 'dismissed', 'corrected'))
                command.add_argument('--proof', help='exact digest from the correction comparison')
                command.add_argument('--operator', required=True)
                command.add_argument('--reason', required=True)
        elif name == 'citation-release':
            command.add_argument('case_id', help='ID of the sealed citation case')
            command.add_argument('bundle', type=Path, help='previously exported closing publication ZIP')
            command.add_argument('output', type=Path, help='new redacted receipt file')
            command.add_argument('--baseline', required=True, type=Path, help='publication ZIP for the case baseline')
        elif name == 'citation-work':
            command.add_argument('--case', dest='case_id', help='inspect decisions and current or sealed evidence')
            command.add_argument('--article', help='focus an enrolled article and compare its source and article wording')
        elif name == 'citation-decide':
            command.add_argument('case_id')
            command.add_argument('article')
            command.add_argument('disposition', choices=('accept', 'request-changes', 'confirm-withdrawal'))
            command.add_argument('--expected', required=True, help='item review token from citation-work')
            command.add_argument('--operator', required=True)
            command.add_argument('--reason', required=True)
        elif name in ('citation-impact', 'citation-case'):
            if name == 'citation-case':
                command.add_argument('--open', metavar='CASE_ID', help='open the case printed by the preview')
            command.add_argument('--against', required=True, type=int, help='baseline frozen revision')
            command.add_argument('--source', required=name == 'citation-case', help='exact public supporting path')
            command.add_argument('--article', help='inspect one exact current writing Markdown path')
        elif name == 'rescue-article':
            command.add_argument('archive', type=Path)
            command.add_argument('slug', help='flat writing article slug')
            command.add_argument('--digest', required=True, help='current revision manifest SHA-256')
            command.add_argument('--archive-id', required=True, help='independently retained archive manifest SHA-256')
            command.add_argument('--show-article', action='store_true', help='show a bounded excerpt of the archived body')
            command.add_argument('--apply', metavar='PLAN_ID', help='install just the reviewed draft')
        elif name == 'clear-release':
            command.add_argument('finding', type=int)
            command.add_argument('mode', choices=('revalidate', 'exception'))
            command.add_argument('--digest', required=True, help='current revision manifest SHA-256')
            command.add_argument('--prior-proof', required=True, help='original correction SHA-256 from release-review')
            command.add_argument('--operator', required=True)
            command.add_argument('--reason', required=True)
        elif name == 'recover':
            command.add_argument('bundle', type=Path)
        elif name == 'decide':
            command.add_argument('decision', choices=['approve', 'request-changes'])
            command.add_argument('--digest', required=True)
            command.add_argument('--reviewer', required=True)
            command.add_argument('--reason', required=True)
        elif name == 'bundle':
            command.add_argument('output', type=Path)
    args = parser.parse_args(argv)
    try:
        repo = Path(ROOT)
        with session(repo) as (con, objects):
            result = operate(repo, con, objects, args)
        if args.command == 'serve':
            serve_preview(*result, args.port)
        elif args.command in ('feedback', 'correction', 'release-review', 'clear-release', 'rescue-article', 'citation-impact', 'citation-case', 'citation-work', 'citation-decide', 'citation-release'):
            print(json.dumps(result, indent=2, ensure_ascii=True))
        elif args.command == 'review' and not args.json:
            print_review(result)
        else:
            dump_json(result)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
        detail = json.dumps(str(exc), ensure_ascii=True) if args.command == 'rescue-article' else str(exc)
        print('Publication failed: %s' % detail, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
