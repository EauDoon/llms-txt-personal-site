"""Build and consume portable, checklist-pinned citation delivery directories."""
import os
from pathlib import Path
import stat
import tempfile

from citation_release import MAX_RECEIPT, _install, _validate, read_checklist, verify_delivery
from publication_bundle import MAX_ARCHIVE, check_location, inspect_bundle
from publication_evidence import load_pinned

MAX_PACKET = 384 * 1024 * 1024


def _copy(source, target, limit):
    """Bound the read and count the bytes actually copied into the new packet."""
    source = check_location(source)
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_NOFOLLOW', 0)
    with os.fdopen(os.open(source, flags), 'rb') as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('packet input must be a regular file within the byte limit')
        count = 0
        with target.open('xb') as dest:
            while chunk := src.read(min(1024 * 1024, limit - count + 1)):
                count += len(chunk)
                if count > limit:
                    raise ValueError('packet exceeds the byte limit')
                dest.write(chunk)
        if count != info.st_size:
            raise ValueError('packet input size changed during copying')
    return count


def _exact_directory(path, names):
    expected = set(names)
    with os.scandir(check_location(path)) as entries:
        for entry in entries:
            if entry.name not in expected:
                raise ValueError('unexpected entry in citation packet')
            expected.remove(entry.name)
    if expected:
        raise ValueError('citation packet is incomplete')


def open_packet(directory, pin, destination=None):
    root = check_location(directory)
    if destination is not None and check_location(destination).is_relative_to(root):
        raise ValueError('restore outside the evidence packet')
    _exact_directory(root, ['checklist.json', 'closing.zip', 'receipts', 'baselines'])
    checklist = root / 'checklist.json'
    _, policies = read_checklist(checklist, pin)
    receipts = root / 'receipts'
    baselines = root / 'baselines'
    _exact_directory(receipts, [key + '.json' for key in policies])
    inputs = []
    baseline_names = set()
    for key in policies:
        receipt = receipts / (key + '.json')
        item = _validate(load_pinned(receipt, key, MAX_RECEIPT))
        name = item['baseline_manifest'] + '.zip'
        baseline_names.add(name)
        inputs.append((key, receipt, baselines / name))
    _exact_directory(baselines, baseline_names)
    members = [checklist, root / 'closing.zip', *(row[1] for row in inputs),
               *(baselines / name for name in baseline_names)]
    if sum(check_location(member).stat().st_size for member in members) > MAX_PACKET:
        raise ValueError('citation packet exceeds the byte limit')
    result = verify_delivery(checklist, pin, root / 'closing.zip', inputs, destination)
    return dict(result, packet_files=len(members), baseline_archives=len(baseline_names))


def pack_delivery(checklist, pin, bundle, inputs, output):
    target = check_location(output)
    if os.path.lexists(target):
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix='.citation-pack-', dir=target.parent) as tmp:
        root = Path(tmp) / 'packet'
        root.mkdir()
        (root / 'receipts').mkdir()
        (root / 'baselines').mkdir()
        order_path = root / 'checklist.json'
        used = _copy(checklist, order_path, 16 * 1024)
        _, policies = read_checklist(order_path, pin)
        if len(inputs) != len(policies) or {row[0] for row in inputs} != set(policies):
            raise ValueError('supply each checklist receipt and baseline exactly once')
        used += _copy(bundle, root / 'closing.zip', MAX_ARCHIVE)
        baseline_sources = {}
        for key, receipt, baseline in inputs:
            cached = root / 'receipts' / (key + '.json')
            used += _copy(receipt, cached, min(MAX_RECEIPT, MAX_PACKET - used))
            item = _validate(load_pinned(cached, key, MAX_RECEIPT))
            old = item['baseline_manifest']
            path = check_location(baseline)
            if old not in baseline_sources:
                used += _copy(path, root / 'baselines' / (old + '.zip'), min(MAX_ARCHIVE, MAX_PACKET - used))
                baseline_sources[old] = path
            elif path != baseline_sources[old]:
                # A second physical archive for a shared baseline must also verify.
                inspect_bundle(path, old)
        result = open_packet(root, pin)
        _install(root, target)
    return {'checklist_sha256': pin, 'release_manifest': result['release_manifest'],
            'cases': len(policies), 'baseline_archives': result['baseline_archives'],
            'packet_files': result['packet_files'], 'packet': str(target)}
