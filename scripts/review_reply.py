"""List reviewable passages and compose a pinned, offline editorial response."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import unicodedata

from console_output import configure
from editorial_diff import MAX_HUNK_LINES, MAX_HUNKS, MAX_LINES, MAX_PATHS
from publication_bundle import check_names
from publication_evidence import DIGEST, MAX_DOSSIER, MAX_RECEIPT, display, load_pinned, write_receipt
from version import __version__

FORMAT = 'site-editorial-reply/1'
DOSSIER = 'site-editorial-dossier/2'
MAX_ANCHORS = MAX_PATHS * MAX_HUNKS * 2
MAX_FINDINGS = 16
MAX_MESSAGE = 500
SEVERITIES = ('note', 'concern', 'blocking')


def _sha(value):
    content = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return hashlib.sha256(content).hexdigest()


def _digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def _plain(value):
    return isinstance(value, str) and all(
        unicodedata.category(c) not in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') for c in value
    )


def make_anchors(editorial_report):
    """Bind each shown nonempty hunk side to its verified file and rendered lines."""
    anchors = []
    for entry in editorial_report['entries']:
        if entry['kind'] not in ('markdown', 'html-text'):
            continue
        # A name that cannot be printed safely cannot be a reply target.
        if not _plain(entry['path']):
            continue
        for hunk in entry['hunks']:
            for side in ('before', 'after'):
                record = entry[side]
                lines = hunk[side + '_lines']
                if not record or not lines:
                    continue
                start = hunk[side + '_start']
                fields = {'kind': entry['kind'], 'path': entry['path'], 'side': side,
                          'start': start, 'end': start + len(lines) - 1, 'file_sha256': record['sha256'],
                          'excerpt_sha256': _sha([display(line) for line in lines])}
                anchors.append(dict(fields, id=_sha(fields)))
    return validate_anchors(anchors)


def validate_anchors(anchors):
    """Check transport shape and internal identity. Operator checks issuance and source bytes."""
    if type(anchors) is not list or len(anchors) > MAX_ANCHORS:
        raise ValueError('invalid anchor count')
    locations = {}
    ids = set()
    names = {'before': set(), 'after': set()}
    keys = {'id', 'kind', 'path', 'side', 'start', 'end', 'file_sha256', 'excerpt_sha256'}
    for item in anchors:
        if type(item) is not dict or set(item) != keys:
            raise ValueError('invalid anchor fields')
        path, kind, side = item['path'], item['kind'], item['side']
        if not _plain(path) or side not in ('before', 'after') or kind not in ('markdown', 'html-text'):
            raise ValueError('invalid anchor path, side or representation')
        if not path.endswith('.md' if kind == 'markdown' else ('.html', '.htm')):
            raise ValueError('anchor representation differs from the public path')
        if not all(_digest(item[key]) for key in ('id', 'file_sha256', 'excerpt_sha256')):
            raise ValueError('invalid anchor SHA-256')
        start, end = item['start'], item['end']
        if (type(start) is not int or type(end) is not int or not 1 <= start <= end <= MAX_LINES
                or end - start + 1 > MAX_HUNK_LINES):
            raise ValueError('invalid anchor line range')
        if item['id'] in ids or _sha({k: item[k] for k in keys if k != 'id'}) != item['id']:
            raise ValueError('duplicate or inconsistent anchor ID')
        ids.add(item['id'])
        names[side].add(path)
        locations.setdefault((path, side), []).append((start, end, item['file_sha256']))
    for side_names in names.values():
        check_names(sorted(side_names))
    for ranges in locations.values():
        last = 0
        digest = ranges[0][2]
        for start, end, current in sorted(ranges):
            if start <= last or current != digest:
                raise ValueError('overlapping or inconsistent anchors in a public file')
            last = end
    return anchors


def _validate_response(reply):
    if type(reply) is not dict or set(reply) != {'format', 'dossier_sha256', 'revision', 'manifest_sha256', 'findings'}:
        raise ValueError('invalid reply fields')
    if reply['format'] != FORMAT or not _digest(reply['dossier_sha256']) or not _digest(reply['manifest_sha256']):
        raise ValueError('invalid reply format or SHA-256')
    if type(reply['revision']) is not int or not 1 <= reply['revision'] <= 2**63 - 1:
        raise ValueError('invalid reply revision')
    findings = reply['findings']
    if type(findings) is not list or len(findings) > MAX_FINDINGS:
        raise ValueError('reply exceeds the finding count limit')
    seen = set()
    for finding in findings:
        if type(finding) is not dict or set(finding) != {'anchor_id', 'severity', 'message'}:
            raise ValueError('invalid finding fields')
        anchor, severity, message = finding['anchor_id'], finding['severity'], finding['message']
        if not _digest(anchor) or severity not in SEVERITIES:
            raise ValueError('invalid finding anchor or severity')
        if not _plain(message) or not 1 <= len(message) <= MAX_MESSAGE or not message.strip():
            raise ValueError('finding message must be a bounded, nonempty single line without control characters')
        signature = (anchor, severity, message)
        if signature in seen:
            raise ValueError('duplicate finding')
        seen.add(signature)
    return reply


def load_response(path, expected_sha):
    """Open a bounded response only when its bytes match a separately supplied SHA-256."""
    if not _digest(expected_sha):
        raise ValueError('expected a 64-character lowercase response SHA-256')
    return _validate_response(load_pinned(path, expected_sha, MAX_RECEIPT))


def _read_dossier(path, expected):
    # Evidence validation imports validate_anchors only for the newer dossier.
    from publication_evidence import validate_dossier
    dossier = load_pinned(path, expected, MAX_DOSSIER)
    validate_dossier(dossier)
    if dossier['format'] != DOSSIER:
        raise ValueError('legacy dossier is read-only; request an anchored dossier')
    return dossier


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version='%(prog)s ' + __version__)
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('anchors', help='list exact reviewed passages and their IDs')
    compose = commands.add_parser('compose', help='write an offline response to a new file')
    for action in (listing, compose):
        action.add_argument('dossier', type=Path)
        action.add_argument('--expected-id', required=True, help='independently retained dossier SHA-256')
    compose.add_argument('output', type=Path)
    choice = compose.add_mutually_exclusive_group(required=True)
    choice.add_argument('--finding', nargs=3, action='append', metavar=('ANCHOR_ID', 'SEVERITY', 'MESSAGE'))
    choice.add_argument('--no-findings', action='store_true')
    args = parser.parse_args(argv)
    try:
        dossier = _read_dossier(args.dossier, args.expected_id)
        if args.command == 'anchors':
            result = {'dossier_sha256': args.expected_id, 'anchors': dossier['anchors']}
        else:
            findings = [{'anchor_id': anchor, 'severity': severity, 'message': msg}
                        for anchor, severity, msg in sorted(args.finding or [])]
            candidate = dossier['receipt']['candidate']
            reply = _validate_response({'format': FORMAT, 'dossier_sha256': args.expected_id,
                                        'manifest_sha256': candidate['manifest_sha256'],
                                        'revision': candidate['revision'], 'findings': findings})
            known = {item['id'] for item in dossier['anchors']}
            if any(f['anchor_id'] not in known for f in findings):
                raise ValueError('finding anchor is absent from this dossier')
            # The operator may run the recipient tools inside a full fork.
            # Keep private findings outside its templates and deployable output.
            from publication import safe_output
            target = safe_output(Path(__file__).resolve().parents[1], args.output)
            output = write_receipt(target, reply)
            result = {'response': output['receipt'], 'response_sha256': output['receipt_sha256']}
        print(json.dumps(result, indent=2, ensure_ascii=True))
    except (ValueError, OSError) as exc:
        print('Review reply failed: ' + display(str(exc)), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
