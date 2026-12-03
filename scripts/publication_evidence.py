"""Check a redacted review receipt against independently supplied publication ZIPs."""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

import citation_impact
from console_output import configure, dump_json
from editorial_diff import editorial_report
from publication_bundle import check_location, restore_bundle, verify_bundle
from version import __version__

FORMAT = 'site-publication-review/1'
DIGEST = re.compile(r'[0-9a-f]{64}')
MAX_RECEIPT = 16 * 1024
DOSSIER = 'site-editorial-dossier/1'
REPLYABLE = 'site-editorial-dossier/2'
MAX_DOSSIER = 512 * 1024


def change_counts(before, after):
    return {
        'added': len(after.keys() - before.keys()),
        'removed': len(before.keys() - after.keys()),
        'changed': sum(before[p] != after[p] for p in before.keys() & after.keys()),
        'unchanged': sum(before[p] == after[p] for p in before.keys() & after.keys()),
    }


def write_receipt(target, receipt):
    data = (json.dumps(receipt, sort_keys=True, ensure_ascii=True, indent=2) + '\n').encode('ascii')
    maximum = MAX_DOSSIER if receipt.get('format') in (DOSSIER, REPLYABLE) else MAX_RECEIPT
    if len(data) > maximum:
        raise ValueError('review packet exceeds size limit; focus a single public path')
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / 'receipt'
        staged.write_bytes(data)
        os.link(staged, target)
    return {'receipt': str(target), 'receipt_sha256': hashlib.sha256(data).hexdigest()}


def unique_pairs(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError('duplicate field in review receipt')
    return record


def shape(obj, keys):
    if type(obj) is not dict or set(obj) != set(keys.split()):
        raise ValueError('unexpected review receipt fields')


def count(value):
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError('invalid review receipt count')


def load_pinned(path, expected, limit):
    if not DIGEST.fullmatch(expected):
        raise ValueError('expected receipt SHA-256 must be 64 lowercase hex characters')
    path = check_location(path)
    if not path.is_file():
        raise ValueError('expected a regular receipt file')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError('review receipt size or SHA-256 differs')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=unique_pairs)
    except (RecursionError, UnicodeError) as exc:
        raise ValueError('invalid review receipt encoding or depth') from exc


def validate_receipt(r):
    shape(r, 'format baseline candidate changes gate_warnings_changed decisions')
    if r['format'] != FORMAT or type(r['gate_warnings_changed']) is not bool:
        raise ValueError('unsupported review receipt')
    for key in ('baseline', 'candidate'):
        side = r[key]
        if key == 'baseline' and side is None:
            continue
        shape(side, 'revision manifest_sha256 warning_count')
        count(side['revision'])
        count(side['warning_count'])
        if not side['revision'] or not isinstance(side['manifest_sha256'], str) or not DIGEST.fullmatch(side['manifest_sha256']):
            raise ValueError('invalid revision or manifest digest')
    shape(r['changes'], 'added removed changed unchanged')
    for n in r['changes'].values():
        count(n)
    states = r['decisions']
    shape(states, 'approvals requests_for_changes latest')
    for n in ('approvals', 'requests_for_changes'):
        count(states[n])
    decisions = states['approvals'] + states['requests_for_changes']
    latest = states['latest']
    if (latest not in ('approve', 'request-changes', None) or (decisions == 0) != (latest is None)
            or (latest == 'approve' and not states['approvals'])
            or (latest == 'request-changes' and not states['requests_for_changes'])):
        raise ValueError('invalid decision summary')
    return r


def display(value):
    return ''.join('\\u%04x' % ord(c) if unicodedata.category(c) in ('Cc', 'Cf') else c for c in value)


def print_review(report):
    print('Revision %d against %d' % (report['revision'], report['base']))
    print('Gate warnings: %d before, %d after (%s)' % (
        report['gate']['before'], report['gate']['after'], 'changed' if report['gate']['changed'] else 'unchanged'))
    changes = report['changes']
    print('Files: {added} added, {removed} removed, {changed} changed, {unchanged} unchanged'.format(**changes))
    for item in report['editorial']['entries']:
        print('\n%s  %s' % (item['change'], display(item['path'])))
        for hunk in item['hunks']:
            print('@@ -%d +%d @@' % (hunk['before_start'], hunk['after_start']))
            for line in hunk['before_lines']:
                print('- ' + display(line))
            for line in hunk['after_lines']:
                print('+ ' + display(line))
        if item['omission']:
            print(display(item['omission']))
    if report['editorial']['omitted_paths']:
        print('\n%d more files; focus with --path' % report['editorial']['omitted_paths'])


def write_dossier(target, receipt, report, focus, *, request_id=None, anchors=None):
    with io.StringIO() as rendered:
        with contextlib.redirect_stdout(rendered):
            print_review(report)
        text = rendered.getvalue()
    document = {'format': DOSSIER, 'receipt': receipt, 'focus': focus, 'review_text': text,
                'entries_shown': len(report['editorial']['entries']), 'omitted_paths': report['editorial']['omitted_paths']}
    if request_id is not None:
        document.update(format=REPLYABLE, request_id=request_id, anchors=anchors)
    return write_receipt(target, document)


def validate_dossier(d):
    fields = 'format receipt focus review_text entries_shown omitted_paths'
    if isinstance(d, dict) and d.get('format') == REPLYABLE:
        from review_reply import validate_anchors
        shape(d, fields + ' request_id anchors')
        if not isinstance(d['request_id'], str) or not re.fullmatch(r'[0-9a-f]{32}', d['request_id']):
            raise ValueError('invalid dossier request ID')
        validate_anchors(d['anchors'])
    else:
        shape(d, fields)
        if d['format'] != DOSSIER:
            raise ValueError('unsupported review dossier')
    if not isinstance(d['review_text'], str):
        raise ValueError('invalid review dossier text')
    if d['focus'] is not None and not isinstance(d['focus'], str):
        raise ValueError('invalid dossier focus')
    validate_receipt(d['receipt'])
    count(d['entries_shown'])
    count(d['omitted_paths'])
    if d['format'] == REPLYABLE:
        for anchor in d['anchors']:
            if (d['focus'] is not None and anchor['path'] != d['focus']) or (
                    anchor['side'] == 'before' and d['receipt']['baseline'] is None):
                raise ValueError('anchor outside the chosen review scope')
    return d


def read_dossier(args):
    d = validate_dossier(load_pinned(args.receipt, args.expected_id, MAX_DOSSIER))
    if args.json:
        return d
    receipt = d['receipt']
    print('Candidate manifest ' + receipt['candidate']['manifest_sha256'])
    if receipt['baseline']:
        print('Baseline manifest ' + receipt['baseline']['manifest_sha256'])
    latest = receipt['decisions']['latest'] or 'pending'
    print('Recorded decision: ' + latest)
    # Treat even an independently pinned dossier as text. Never render markup or control bytes.
    for line in d['review_text'].split('\n'):
        print(display(line))
    return None


def from_bundles(args):
    r = validate_receipt(load_pinned(args.receipt, args.expected_id, MAX_RECEIPT))
    if bool(r['baseline']) != bool(args.baseline):
        raise ValueError('supply the receipt baseline ZIP exactly when a baseline revision exists')
    before_id = r['baseline']['manifest_sha256'] if r['baseline'] else None
    after_id = r['candidate']['manifest_sha256']
    with tempfile.TemporaryDirectory() as tmp:
        def inspect(path, digest, side):
            if args.command == 'verify':
                return verify_bundle(path, digest)['files'], None
            directory = Path(tmp) / side
            hashes = restore_bundle(path, directory, digest)['files']
            return hashes, directory
        before, base_dir = inspect(args.baseline, before_id, 'before') if before_id else ({}, None)
        after, after_dir = inspect(args.bundle, after_id, 'after')
        counts = change_counts(before, after)
        if counts != r['changes']:
            raise ValueError('review receipt changes differ from verified ZIP inventories')
        if args.command == 'verify':
            return {'receipt_sha256': args.expected_id, 'verified_candidate': after_id,
                    'verified_baseline': before_id, 'verified_changes': counts,
                    'recorded_decisions': r['decisions']}
        def records(directory, hashes):
            return {name: {'path': name, 'bytes': (directory / name).stat().st_size, 'sha256': digest}
                    for name, digest in hashes.items()}
        if args.command == 'citation-impact':
            if base_dir is None:
                raise ValueError('citation impact requires a real baseline revision')
            return dict(citation_impact.report(base_dir, records(base_dir, before), after_dir, records(after_dir, after),
                                               source=args.source, article=args.article),
                        revision=r['candidate']['revision'], baseline_revision=r['baseline']['revision'])
        return {'revision': r['candidate']['revision'], 'base': r['baseline']['revision'] if r['baseline'] else 0,
                'changes': counts, 'gate': {'before': r['baseline']['warning_count'] if r['baseline'] else 0,
                                           'after': r['candidate']['warning_count'], 'changed': r['gate_warnings_changed']},
                'editorial': editorial_report(base_dir, records(base_dir, before), after_dir,
                                              records(after_dir, after), args.path)}


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version='%(prog)s ' + __version__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('verify', 'review', 'citation-impact'):
        cmd = sub.add_parser(name)
        cmd.add_argument('receipt', type=Path)
        cmd.add_argument('bundle', type=Path)
        cmd.add_argument('--expected-id', required=True, help='separately retained receipt SHA-256')
        cmd.add_argument('--baseline', type=Path, help='ZIP for the baseline revision')
        if name == 'citation-impact':
            cmd.add_argument('--source', help='focus one exact public supporting path')
            cmd.add_argument('--article', help='inspect one exact current writing Markdown path')
        if name == 'review':
            cmd.add_argument('--path', help='show one exact public path')
            cmd.add_argument('--json', action='store_true')
    release = sub.add_parser('citation-release', help='inspect a sealed case against two independent public ZIPs')
    release.add_argument('receipt', type=Path)
    release.add_argument('bundle', type=Path, help='closing publication ZIP')
    release.add_argument('--baseline', required=True, type=Path, help='case baseline publication ZIP')
    release.add_argument('--expected-id', required=True, help='separately retained receipt SHA-256')
    release.add_argument('--require-cited', action='store_true',
                         help='require all retained articles to cite the available closing source')
    release.add_argument('--restore', type=Path, help='install the verified closing site in a new directory')
    batch = sub.add_parser('citation-delivery', help='verify every case on a pinned checklist before restoring')
    batch.add_argument('checklist', type=Path)
    batch.add_argument('bundle', type=Path)
    batch.add_argument('--expected-id', required=True, help='separately retained checklist SHA-256')
    batch.add_argument('--case', nargs=3, action='append', required=True, metavar=('PIN', 'RECEIPT', 'BASELINE'))
    batch.add_argument('--restore', type=Path, help='install the verified release in a fresh directory')
    pack = sub.add_parser('citation-pack', help='prepare a portable directory of every required citation artifact')
    pack.add_argument('checklist', type=Path)
    pack.add_argument('bundle', type=Path)
    pack.add_argument('destination', type=Path)
    pack.add_argument('--expected-id', required=True)
    pack.add_argument('--case', nargs=3, action='append', required=True, metavar=('PIN', 'RECEIPT', 'BASELINE'))
    packet = sub.add_parser('citation-open', help='verify a relocated citation packet and optionally install its site')
    packet.add_argument('packet', type=Path)
    packet.add_argument('--expected-id', required=True)
    packet.add_argument('--restore', type=Path)
    read = sub.add_parser('read', help='read a review-only dossier without the publication ZIPs')
    read.add_argument('receipt', type=Path)
    read.add_argument('--expected-id', required=True)
    read.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    try:
        if args.command in ('citation-pack', 'citation-open'):
            from citation_packet import open_packet, pack_delivery
            if args.command == 'citation-pack':
                result = pack_delivery(args.checklist, args.expected_id, args.bundle, args.case, args.destination)
            else:
                result = open_packet(args.packet, args.expected_id, args.restore)
            print(json.dumps(result, indent=2, ensure_ascii=True))
            return 0
        if args.command == 'citation-delivery':
            from citation_release import verify_delivery
            result = verify_delivery(args.checklist, args.expected_id, args.bundle, args.case, args.restore)
            print(json.dumps(result, indent=2, ensure_ascii=True))
            return 0
        if args.command == 'citation-release':
            from citation_release import verify_receipt
            report = verify_receipt(args.receipt, args.bundle, args.expected_id, args.baseline, args.restore,
                                    require_cited=args.require_cited)
            print(json.dumps(report, indent=2, ensure_ascii=True))
            return 0
        if args.command == 'read':
            document = read_dossier(args)
            if document is not None:
                # Escape terminal controls and direction marks in arbitrary dossier strings.
                print(json.dumps(document, indent=2, ensure_ascii=True))
            return 0
        report = from_bundles(args)
        if args.command == 'review' and not args.json:
            print_review(report)
        elif args.command == 'citation-impact':
            print(json.dumps(report, indent=2, ensure_ascii=True))
        else:
            dump_json(report)
    except (ValueError, OSError) as exc:
        print('Evidence check failed: %s' % display(str(exc)), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
