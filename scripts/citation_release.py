"""Verify the public byte evidence in a pinned citation-case receipt against two offline ZIPs."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import citation_impact
from editorial_diff import ExcerptLimit, MAX_PAGE_BYTES, MAX_READ_BYTES
from publication_bundle import check_location, check_names, inspect_bundle
from publication_evidence import load_pinned
from publication_rollback import origin

FORMAT = 'site-citation-release/1'
MAX_RECEIPT = 512 * 1024
DIGEST = re.compile(r'[0-9a-f]{64}')
TOP = {'format', 'case_id', 'baseline_manifest', 'issued_manifest', 'release_manifest', 'site', 'source', 'items'}
ROW = {'article', 'disposition', 'article_sha256', 'companion_sha256', 'source_member', 'source_sha256'}


def _digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def _path(value):
    if not isinstance(value, str):
        raise ValueError('expected a public member name')
    check_names([value])


def _validate(payload):
    if type(payload) is not dict or set(payload) != TOP or payload['format'] != FORMAT:
        raise ValueError('unexpected citation release receipt fields or format')
    if not all(_digest(payload[key]) for key in ('case_id', 'baseline_manifest', 'issued_manifest', 'release_manifest')):
        raise ValueError('invalid citation release digest')
    origin(payload['site'])
    _path(payload['source'])
    items = payload['items']
    if type(items) is not list or not 1 <= len(items) <= citation_impact.MAX_ARTICLES:
        raise ValueError('invalid citation release item count')
    names = []
    for item in items:
        if type(item) is not dict or set(item) != ROW:
            raise ValueError('unexpected citation release item fields')
        name = item['article']
        if not isinstance(name, str) or not re.fullmatch(r'writing/[^/]+\.md', name):
            raise ValueError('expected a flat public writing Markdown path')
        names.append(name)
        if item['disposition'] not in ('accept', 'confirm-withdrawal'):
            raise ValueError('invalid citation release disposition')
        for key in ('article_sha256', 'companion_sha256', 'source_sha256'):
            if item[key] is not None and not _digest(item[key]):
                raise ValueError('invalid citation release member digest')
        member = item['source_member']
        if member is not None:
            _path(member)
            if member not in (payload['source'], payload['source'] + '/index.html'):
                raise ValueError('release source member differs from the cited path')
        if (member is None) != (item['source_sha256'] is None):
            raise ValueError('release source member and digest must be supplied together')
        absent = item['article_sha256'] is None and item['companion_sha256'] is None
        if absent != (item['disposition'] == 'confirm-withdrawal'):
            raise ValueError('withdrawal requires both article and companion to be absent')
    check_names(names)
    if names != sorted(names):
        raise ValueError('receipt article paths must be sorted')
    return payload


def write_receipt(path, payload):
    """Write deterministic allowlisted fields after the issuer has inspected both archives."""
    _validate(payload)
    data = (json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True) + '\n').encode('ascii')
    if len(data) > MAX_RECEIPT:
        raise ValueError('citation release receipt exceeds the byte limit')
    target = check_location(path)
    with tempfile.TemporaryDirectory(prefix='.citation-receipt-', dir=target.parent) as tmp:
        staged = Path(tmp) / 'receipt.json'
        staged.write_bytes(data)
        os.link(staged, target)
    return {'receipt': str(target), 'receipt_sha256': hashlib.sha256(data).hexdigest()}


def _archive(path, expected_id, site, directory):
    directory.mkdir()
    archive = inspect_bundle(path, expected_id, directory, include_site=True)
    if origin(archive['site']) != site:
        raise ValueError('citation release origin differs from the verified publication')
    return {name: {'path': name, 'sha256': digest, 'bytes': (directory / name).stat().st_size}
            for name, digest in archive['files'].items()}


def _source(files, name):
    member = citation_impact.resolved_member(files, name)
    return {'member': member, 'sha256': files[member]['sha256'] if member is not None else None}


def _page(files, name):
    return {'article_sha256': files.get(name, {}).get('sha256'),
            'companion_sha256': files.get(name[:-3] + '.html', {}).get('sha256')}


def _observation(name, source, site, directory, files, page, budget, *, closing):
    observation = dict(page, complete_local_inventory=False, reason=None)
    if page['article_sha256'] is None:
        if page['companion_sha256'] is None:
            return dict(observation, status='withdrawn' if closing else 'absent', complete_local_inventory=True)
        return dict(observation, status='incomplete', reason='Only the HTML companion is present')
    article_bytes = files[name]['bytes']
    if article_bytes > MAX_PAGE_BYTES or article_bytes > budget['bytes'] or budget['links'] == 0:
        return dict(observation, status='incomplete', reason='Focused or aggregate scan budget reached')
    budget['bytes'] -= article_bytes
    try:
        targets, coverage, used_links = citation_impact.scan_article(directory, files[name], site, budget['links'])
    except ExcerptLimit as exc:
        return dict(observation, status='incomplete', reason=str(exc))
    budget['links'] -= used_links
    observed = any(path == source or citation_impact.resolved_member(files, path) == source for path in targets)
    complete = not any(coverage[key] for key in ('links_omitted', 'query', 'unresolved'))
    if observed:
        status = 'observed'
    elif complete:
        status = 'not-observed'
    else:
        status = 'incomplete'
    return dict(observation, status=status, complete_local_inventory=complete,
                reason=None if complete else 'Citation inventory is incomplete; see coverage', coverage=coverage)


def _install(staged, target):
    """Publish a completed directory atomically, even if another process claims the name."""
    if os.name == 'nt':
        staged.rename(target)  # Windows Rename fails if the destination already exists.
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin' and hasattr(libc, 'renamex_np'):
        # Darwin RENAME_EXCL
        status = libc.renamex_np(os.fsencode(staged), os.fsencode(target), 4)
    elif hasattr(libc, 'renameat2'):
        # Linux AT_FDCWD, RENAME_NOREPLACE. Both paths are absolute.
        status = libc.renameat2(-100, os.fsencode(staged), -100, os.fsencode(target), 1)
    else:
        raise OSError('filesystem platform lacks atomic non-overwriting directory restore')
    if status:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), target)


def _inspect_case(payload, site, base_dir, before, release_dir, after, require_cited):
    source = payload['source']
    old_source, new_source = _source(before, source), _source(after, source)
    if old_source['member'] is None and new_source['member'] is None:
        raise ValueError('cited source is absent from both verified public archives')
    pairs = []
    for item in payload['items']:
        name = item['article']
        old, new = _page(before, name), _page(after, name)
        if not any(old.values()) and not any(new.values()):
            raise ValueError('enrolled article is absent from both verified public archives')
        if any(item[k] != v for k, v in new.items()):
            raise ValueError('article or companion digest differs from the closing ZIP')
        if item['source_member'] != new_source['member'] or item['source_sha256'] != new_source['sha256']:
            raise ValueError('source member or digest differs from the closing ZIP')
        pairs.append((item, old, new))
    rows = []
    # Each independently verified archive gets its own rendering allowance.
    # An incomplete baseline cannot consume the closing release's allowance.
    base_budget = {'bytes': MAX_READ_BYTES, 'links': citation_impact.MAX_LINKS}
    release_budget = base_budget.copy()
    for item, old, new in pairs:
        name = item['article']
        rows.append({'article': name, 'disposition': item['disposition'],
                     'baseline': _observation(name, old_source['member'] or source, site, base_dir, before,
                                              old, base_budget, closing=False),
                     'closing': _observation(name, new_source['member'] or source, site, release_dir, after,
                                             new, release_budget, closing=True)})
    if require_cited:
        accepted = [row for row in rows if row['disposition'] == 'accept']
        if (not accepted or new_source['member'] is None
                or any(row['closing']['status'] != 'observed' for row in accepted)):
            raise ValueError('require-cited needs present support and an observed closing link in every accepted article')
    return {'format': 'site-citation-release-verification/1', 'case_id': payload['case_id'],
              'site': site, 'source': source, 'baseline_manifest': payload['baseline_manifest'],
              'issued_manifest': payload['issued_manifest'], 'release_manifest': payload['release_manifest'],
              'baseline_source': old_source, 'closing_source': new_source, 'items': rows, 'require_cited': require_cited,
              'issuer_claims': ['case_id', 'issued_manifest', 'enrollment', 'dispositions'],
              'verified': ['baseline and closing ZIP inventories', 'site origin', 'closing item hashes and withdrawal',
                           'reported static link observations'],
              'restored': None}


def inspect_archives(payload, baseline, bundle, destination=None, *, require_cited=False):
    """Prove closing hashes and observations, then optionally install the verified tree."""
    _validate(payload)
    site = origin(payload['site'])
    target = check_location(destination) if destination is not None else None
    if target is not None and os.path.lexists(target):
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix='.citation-release-', dir=target.parent if target else None) as tmp:
        base_dir, release_dir = Path(tmp) / 'baseline', Path(tmp) / 'release'
        before = _archive(baseline, payload['baseline_manifest'], site, base_dir)
        after = _archive(bundle, payload['release_manifest'], site, release_dir)
        result = _inspect_case(payload, site, base_dir, before, release_dir, after, require_cited)
        if target is not None:
            _install(release_dir, target)
            result['restored'] = str(target)
        return result


def read_checklist(checklist, pin):
    order = load_pinned(checklist, pin, 16 * 1024)
    if (type(order) is not dict or set(order) != {'format', 'release_manifest', 'cases'}
            or order['format'] != 'site-citation-delivery/1' or not _digest(order['release_manifest'])
            or type(order['cases']) is not list or not 1 <= len(order['cases']) <= 8):
        raise ValueError('invalid citation delivery checklist (one to eight cases)')
    policies = {}
    for row in order['cases']:
        if (type(row) is not dict or set(row) != {'receipt_sha256', 'require_cited'}
                or not _digest(row['receipt_sha256']) or type(row['require_cited']) is not bool
                or row['receipt_sha256'] in policies):
            raise ValueError('expected distinct receipt pins with explicit citation policies')
        policies[row['receipt_sha256']] = row['require_cited']
    return order, policies


def verify_delivery(checklist, pin, bundle, inputs, destination=None):
    """Check every required case before installing one closing ZIP."""
    order, policies = read_checklist(checklist, pin)
    if len(inputs) != len(policies) or {entry[0] for entry in inputs} != set(policies):
        raise ValueError('supply each required receipt and baseline exactly once')
    cases = {}
    identifiers = set()
    for expected, receipt, baseline in inputs:
        payload = _validate(load_pinned(Path(receipt), expected, MAX_RECEIPT))
        if payload['release_manifest'] != order['release_manifest'] or payload['case_id'] in identifiers:
            raise ValueError('required receipts must cover distinct cases at the same closing release')
        identifiers.add(payload['case_id'])
        cases[expected] = (payload, baseline)
    target = check_location(destination) if destination is not None else None
    if target is not None and os.path.lexists(target):
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix='.citation-delivery-', dir=target.parent if target else None) as tmp:
        release_dir = Path(tmp) / 'release'
        first = cases[next(iter(policies))][0]
        site = origin(first['site'])
        after = _archive(bundle, order['release_manifest'], site, release_dir)
        reports = []
        for expected, strict in policies.items():
            payload, baseline = cases[expected]
            if origin(payload['site']) != site:
                raise ValueError('receipt origin differs from closing site')
            # Keep only one baseline on disk while the verified closing tree is held for installation.
            with tempfile.TemporaryDirectory(dir=tmp) as scratch:
                base_dir = Path(scratch) / 'baseline'
                before = _archive(baseline, payload['baseline_manifest'], site, base_dir)
                report = _inspect_case(payload, site, base_dir, before, release_dir, after, strict)
                reports.append(dict(report, receipt_sha256=expected))
        if target is not None:
            _install(release_dir, target)
        return {'format': 'site-citation-delivery-verification/1', 'checklist_sha256': pin,
                'release_manifest': order['release_manifest'], 'cases': reports,
                'restored': str(target) if target else None}


def verify_receipt(receipt, bundle, expected_id, baseline, destination=None, *, require_cited=False):
    """The independent receipt pin protects operator claims. The ZIPs establish public byte identity."""
    if not _digest(expected_id):
        raise ValueError('expected a separately supplied citation receipt SHA-256')
    payload = load_pinned(receipt, expected_id, MAX_RECEIPT)
    return dict(inspect_archives(payload, baseline, bundle, destination, require_cited=require_cited),
                receipt_sha256=expected_id)
