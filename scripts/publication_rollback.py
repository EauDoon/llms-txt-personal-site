"""Plan a local rollback between pinned public ZIPs and check the materialized site."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

from build import is_link_like
from build_inventory import MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES
from editorial_diff import editorial_report
from publication_bundle import MANIFEST, check_location, inspect_bundle, restore_bundle
from version import __version__


def origin(site):
    if not isinstance(site, str) or not site.startswith('https://') or not site.endswith('/'):
        raise ValueError('rollback requires a public HTTPS origin in each manifest')
    host = site[8:-1]
    if (len(host) > 253 or
            not all(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', part) for part in host.split('.'))):
        raise ValueError('invalid publication origin')
    return 'https://' + host.lower() + '/'


def plan_pair(args):
    current = inspect_bundle(args.current, args.current_id, include_site=True)
    target = inspect_bundle(args.target, args.target_id, include_site=True)
    site = origin(current['site'])
    if site != origin(target['site']):
        raise ValueError('the two publication origins differ')
    before, after = current['files'], target['files']
    shared = before.keys() & after.keys()
    plan = {'format': 'site-rollback-plan/1', 'site': site,
            'current_manifest': current['candidate_id'], 'target_manifest': target['candidate_id'],
            'retire': sorted(before.keys() - after.keys()), 'restore': sorted(after.keys() - before.keys()),
            'replace': sorted(name for name in shared if before[name] != after[name]),
            'unchanged': sum(before[name] == after[name] for name in shared)}
    canonical = json.dumps(plan, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return dict(plan, plan_id=hashlib.sha256(canonical).hexdigest()), before, after


def wording(args, before, after):
    if args.path not in before and args.path not in after:
        raise ValueError('exact public path absent from both bundles')
    with tempfile.TemporaryDirectory() as work:
        def side(archive, digest, hashes, name):
            directory = Path(work) / name
            restore_bundle(archive, directory, digest)
            records = {}
            if args.path in hashes:
                records[args.path] = {'path': args.path, 'bytes': (directory / args.path).stat().st_size,
                                      'sha256': hashes[args.path]}
            return directory, records
        current_dir, current = side(args.current, args.current_id, before, 'current')
        target_dir, target = side(args.target, args.target_id, after, 'target')
        return editorial_report(current_dir, current, target_dir, target, args.path)


def directories(files):
    parents = set()
    for name in files:
        while '/' in name:
            name = name.rsplit('/', 1)[0]
            parents.add(name)
    return parents


def file_hash(path, initial):
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(initial, opened) or initial.st_size != opened.st_size:
            raise ValueError('local tree changed during readback')
        hasher = hashlib.sha256()
        remaining = initial.st_size
        while remaining:
            data = stream.read(min(remaining, 1024 * 1024))
            if not data:
                raise ValueError('local file shortened during readback')
            hasher.update(data)
            remaining -= len(data)
        if stream.read(1) or os.fstat(stream.fileno()).st_mtime_ns != initial.st_mtime_ns:
            raise ValueError('local file changed during readback')
    return hasher.hexdigest()


def check_tree(root, before, after):
    root = check_location(root)
    if not root.is_dir():
        raise ValueError('readback needs a real local directory')
    expected_dirs = directories(after)
    known_dirs = directories(before) | expected_dirs
    missing = set(after)
    changed, wrong_type, retired, retired_dirs = [], [], [], []
    extra = total = visited = 0
    pending = [root]
    # Unknown subtrees stay opaque. Bound the number of extra entries even in
    # known directories. Unrecognized names and contents never enter the report.
    limit = len(before.keys() | after.keys()) + len(known_dirs) + MAX_FILES
    while pending:
        directory = pending.pop()
        if is_link_like(directory):
            raise ValueError('local directory changed during readback')
        with os.scandir(directory) as entries:
            for entry in entries:
                visited += 1
                if visited > limit:
                    raise ValueError('local directory exceeds the rollback entry limit')
                path = Path(entry.path)
                name = path.relative_to(root).as_posix()
                info = path.lstat()
                link = is_link_like(path)
                if not link and stat.S_ISDIR(info.st_mode) and name in known_dirs:
                    if name in after:
                        missing.discard(name)
                        wrong_type.append(name)
                    elif name not in expected_dirs:
                        retired_dirs.append(name)
                    pending.append(path)
                elif name in after:
                    missing.discard(name)
                    if link or not stat.S_ISREG(info.st_mode):
                        wrong_type.append(name)
                        continue
                    if name != MANIFEST:
                        total += info.st_size
                    if info.st_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                        raise ValueError('local tree exceeds publication byte limits')
                    if file_hash(path, info) != after[name]:
                        changed.append(name)
                elif name in expected_dirs:
                    wrong_type.append(name)
                elif name in before or name in known_dirs:
                    retired.append(name)
                else:
                    extra += 1
    return {'exact': not any((missing, changed, wrong_type, retired, retired_dirs, extra)),
            'missing': sorted(missing), 'changed': sorted(changed), 'wrong_type': sorted(wrong_type),
            'retired_paths_present': sorted(retired), 'retired_directories_present': sorted(retired_dirs),
            'unknown_entries': extra}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version='%(prog)s ' + __version__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name, description in (('plan', 'review paths changed by restoring the target'),
                              ('prepare', 'materialize the pinned target in a fresh directory'),
                              ('check', 'audit an existing local directory against the target')):
        sub = commands.add_parser(name, help=description)
        sub.add_argument('current', type=Path)
        sub.add_argument('target', type=Path)
        sub.add_argument('--current-id', required=True, help='trusted current manifest SHA-256')
        sub.add_argument('--target-id', required=True, help='trusted target manifest SHA-256')
        if name == 'plan':
            sub.add_argument('--path', help='compare wording at one exact public path')
        else:
            sub.add_argument('directory', type=Path)
            sub.add_argument('--plan-id', required=True, help='direction-bound SHA-256 from plan')
    args = parser.parse_args(argv)
    try:
        plan, before, after = plan_pair(args)
        if args.command == 'plan':
            result = plan
            if args.path is not None:
                result['editorial'] = wording(args, before, after)
        else:
            if args.plan_id != plan['plan_id']:
                raise ValueError('plan ID differs; review the selected bundles and direction')
            if args.command == 'prepare':
                destination = check_location(args.directory)
                if os.path.lexists(destination):
                    raise ValueError('prepare requires a fresh destination')
                with tempfile.TemporaryDirectory(dir=destination.parent, prefix='.rollback-') as work:
                    staged = Path(work) / 'site'
                    restore_bundle(args.target, staged, args.target_id)
                    result = check_tree(staged, before, after)
                    if not result['exact']:
                        raise ValueError('materialized bundle failed its independent readback')
                    if os.path.lexists(destination):
                        raise ValueError('destination already exists')
                    staged.rename(destination)
            else:
                result = check_tree(args.directory, before, after)
            result.update(plan_id=plan['plan_id'], target_manifest=plan['target_manifest'])
        print(json.dumps(result, indent=2, ensure_ascii=True))
        return 0 if result.get('exact', True) else 1
    except (ValueError, OSError) as exc:
        # OSError filenames may identify local material outside the public ZIPs.
        detail = type(exc).__name__ if isinstance(exc, OSError) else str(exc)
        print('Rollback failed: ' + json.dumps(detail, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
