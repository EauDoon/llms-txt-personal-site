"""Review exact candidate output changes without replacing the current site."""
import argparse
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from build import ROOT, build_site_staged, is_link_like, json_block, load_config, paths_overlap
from build_inventory import MAX_FILE_BYTES, MAX_TOTAL_BYTES, inventory
from check_artifacts import audit
from console_output import configure, dump_json
from version import __version__


def snapshot(root):
    root = Path(root)
    if not os.path.lexists(root):
        return {}
    if is_link_like(root) or not root.is_dir():
        raise ValueError('current output must be a real directory')
    records = inventory(root)
    manifest = root / 'content-manifest.json'
    if manifest.is_file():
        size = manifest.stat().st_size
        if size > MAX_FILE_BYTES or size + sum(row['bytes'] for row in records) > MAX_TOTAL_BYTES:
            raise ValueError('current output including manifest exceeds the byte budget')
        records.append({'path': manifest.name, 'bytes': size, 'sha256': hashlib.sha256(manifest.read_bytes()).hexdigest()})
    return {row['path']: row for row in records}


def gate_report(stdout):
    """Return the gate's --json document, or None when its output is not one."""
    try:
        document = json.loads(stdout)
    except ValueError:
        return None
    if not isinstance(document, dict) or not isinstance(document.get('passed'), bool) or not all(
            isinstance(document.get(key), list) and all(isinstance(item, str) for item in document[key])
            for key in ('failures', 'warnings')):
        return None
    return document


def validate_candidate(candidate, cfg, root):
    """Run the same offline structural and quality checks for every candidate."""
    errors = audit(candidate)
    if errors:
        raise ValueError('candidate artifact audit failed: ' + '; '.join(errors))
    config = root / 'public-config.json'
    config.write_text(json.dumps({key: value for key, value in cfg.items() if key not in {'JSON_LD', 'EMAIL_URI'}}), encoding='utf-8')
    # The gate writes UTF-8 when told to. Decoding its output in the
    # locale code page mangled non-ASCII text, or stopped on it.
    result = subprocess.run([sys.executable, str(Path(ROOT) / 'scripts' / 'quality_check.py'),
                             '--site', str(candidate), '--config', str(config), '--json'], capture_output=True,
                            encoding='utf-8', errors='replace', timeout=120,
                            env=dict(os.environ, PYTHONIOENCODING='utf-8'))
    gate = gate_report(result.stdout)
    if result.returncode or not gate or not gate['passed'] or gate['failures']:
        if gate and gate['failures']:
            raise ValueError('candidate quality gate failed:\n' + '\n'.join('- ' + item for item in gate['failures']))
        if not result.returncode:
            raise ValueError('candidate quality gate did not return a valid passing JSON report')
        raise ValueError('candidate quality gate failed:\n' + (result.stdout + result.stderr)[-6000:])
    return gate


class Bookmarks(HTMLParser):
    """Collect fragment destinations in the page, excluding inert template contents."""
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.templates = 0

    def handle_starttag(self, tag, attrs):
        if not self.templates:
            for key, value in attrs:
                if value and (key == "id" or (tag == "a" and key == "name")):
                    self.ids.add(value)
        if tag == "template":
            self.templates += 1

    def handle_endtag(self, tag):
        if tag == "template" and self.templates:
            self.templates -= 1


def continuity_report(current, candidate, added, changed, removed):
    """Find lost fragment addresses and group possible file moves by exact bytes."""
    def ids(path):
        doc = Bookmarks()
        doc.feed(path.read_text(encoding="utf-8"))
        doc.close()
        return doc.ids

    lost = []
    for row in changed:
        name = row["path"]
        if name.lower().endswith(".html"):
            missing = ids(current / name) - ids(candidate / name)
            lost.extend("/" + quote(name) + "#" + quote(key, safe="") for key in sorted(missing))

    def groups(records):
        by_hash = {}
        for row in records:
            by_hash.setdefault(row["sha256"], []).append(row["path"])
        return by_hash

    old, new = groups(removed), groups(added)
    exact, ambiguous = [], []
    for digest, sources in old.items():
        destinations = new.get(digest, [])
        if not destinations:
            continue
        if len(sources) == len(destinations) == 1:
            exact.append({"from": sources[0], "to": destinations[0]})
        else:
            ambiguous.append({"from": sources, "to": destinations})
    return {"lostBookmarks": lost, "exactMoves": exact, "ambiguousMoves": ambiguous}


def review_candidate(template, current, cfg, *, continuity=False):
    current = Path(current).absolute()
    if paths_overlap(os.path.realpath(template), os.path.realpath(current)):
        raise ValueError('template and current output must not overlap')
    before = snapshot(current)
    current_issues = []
    if current.exists():
        try:
            current_issues = audit(current)
        except (OSError, ValueError, TypeError) as exc:
            current_issues = ['current artifact audit: ' + str(exc)]
    with tempfile.TemporaryDirectory(prefix='.site-review-', dir=current.parent) as directory:
        root = Path(directory)
        candidate = root / 'site'
        with contextlib.redirect_stdout(io.StringIO()):
            build_site_staged(str(template), str(candidate), dict(cfg, **json_block(cfg)))
        gate = validate_candidate(candidate, cfg, root)
        after = snapshot(candidate)
        added = [after[name] for name in sorted(after.keys() - before.keys())]
        removed = [before[name] for name in sorted(before.keys() - after.keys())]
        changed = [{'path': name, 'before': before[name], 'after': after[name]}
                   for name in sorted(before.keys() & after.keys()) if before[name] != after[name]]
        extra = {}
        if continuity:
            extra["continuity"] = continuity_report(current, candidate, added, changed, removed)
        if before != snapshot(current):
            raise ValueError('current output changed during review; retry against a stable directory')
        return {**extra, 'version': 1, 'status': 'candidate-passed',
                'scope': 'Local byte comparison and structural checks, not fact approval or deployment.',
                'candidate_manifest_sha256': after['content-manifest.json']['sha256'],
                'quality_warnings': len(gate['warnings']) if gate else None,
                'quality_warning_messages': list(gate['warnings']) if gate else None,
                'current_artifact_issues': current_issues, 'added': added, 'changed': changed, 'removed': removed,
                'unchanged': len(before.keys() & after.keys()) - len(changed)}


def main(argv=None):
    configure()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    parser.add_argument('--json', action='store_true', help='emit exact path/byte/hash records as JSON')
    parser.add_argument('--continuity', action='store_true',
                        help='find lost HTML bookmarks and possible moves of byte-identical files')
    parser.add_argument('--check', action='store_true',
                        help='exit 2 when a passing candidate differs from current output; never replace it')
    args = parser.parse_args(argv)
    try:
        options = {"continuity": True} if args.continuity else {}
        report = review_candidate(Path(ROOT) / 'template', Path(ROOT) / 'site', load_config(), **options)
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, 'Build review failed: %s\n' % exc)
    if args.json:
        dump_json(report)
    else:
        print('Candidate passed the quality gate and artifact audit. Current site was not replaced.')
        for kind in ('added', 'changed', 'removed'):
            print('%s: %d' % (kind.title(), len(report[kind])))
            for row in report[kind]:
                print('  ' + row['path'])
        print('Unchanged: %d' % report['unchanged'])
        if args.continuity:
            changes = report["continuity"]
            for address in changes["lostBookmarks"]:
                print("Lost bookmark: " + address)
            for move in changes["exactMoves"]:
                print("Possible move: " + move["from"] + " -> " + move["to"])
            for group in changes["ambiguousMoves"]:
                print("Ambiguous move: " + ", ".join(group["from"]) + " -> " + ", ".join(group["to"]))
        for warning in report['quality_warning_messages'] or []:
            print('Quality gate warning: ' + warning)
        for issue in report['current_artifact_issues']:
            print('Current output issue: ' + issue)
        print('Candidate manifest SHA-256: ' + report['candidate_manifest_sha256'])
    if args.check and any(report[kind] for kind in ('added', 'changed', 'removed')):
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
