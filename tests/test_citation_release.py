"""Exchange a closed citation case between separate, offline publisher and recipient workspaces."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

import test_citation_impact as fixtures
from test_article_rescue import approve, cli
from build_inventory import run as inventory
from publication_bundle import MANIFEST, create_bundle, restore_bundle

ROOT = Path(__file__).resolve().parents[1]
FIRST, SECOND = 'writing/dispatch.md', 'writing/second.md'


def dispositions(repo, revision, case, outcomes):
    detail = cli(repo, 'citation-work', revision['revision'], '--case', case)
    for item in detail['items']:
        outcome = outcomes[item['article']]
        cli(repo, 'citation-decide', revision['revision'], case, item['article'], outcome,
            '--expected', item['review_token'], '--operator', 'PRIVATE_CASE_EDITOR',
            '--reason', 'PRIVATE_CASE_REASON')


def recipient(repo, *args, succeed=True):
    call = subprocess.run([sys.executable, 'scripts/publication_evidence.py', 'citation-release', *map(str, args)],
                          cwd=repo, text=True, encoding='utf-8', capture_output=True, timeout=90)
    if succeed:
        if call.returncode:
            raise AssertionError(call.stderr)
        return json.loads(call.stdout)
    if not call.returncode or 'Traceback' in call.stderr:
        raise AssertionError((call.returncode, call.stderr))
    return call.stderr


def digest(content):
    return hashlib.sha256(content).hexdigest()


class CitationReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CitationTests.setUpClass()
        cls.addClassCleanup(fixtures.CitationTests.doClassCleanups)
        cls.fixture = fixtures.CitationTests.fixture
        options = ('citation-case', 2, '--against', 1, '--source', 'support.txt')
        cls.case = cli(cls.fixture, *options)['case_id']
        cli(cls.fixture, *options, '--open', cls.case)
        # A genuinely changed article removes its source link. Another is withdrawn.
        (cls.fixture / 'template' / FIRST).write_bytes(b'# Dispatch\n\nA new assessment without the citation.\n')
        (cls.fixture / 'template' / SECOND).unlink()
        cls.closing = cli(cls.fixture, 'stage')
        dispositions(cls.fixture, cls.closing, cls.case, {FIRST: 'accept', SECOND: 'confirm-withdrawal'})
        approve(cls.fixture, cls.closing, 'release.zip')
        cls.export = ('citation-release', cls.closing['revision'], cls.case, 'release.zip')
        cls.pin = cli(cls.fixture, *cls.export, 'case.json', '--baseline', 'old.zip')['receipt_sha256']

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def detached(self):
        for n in ('old.zip', 'release.zip', 'case.json'):
            shutil.copyfile(self.fixture / n, self.root / n)
        shutil.copytree(ROOT / 'scripts', self.root / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        return self.root

    def test_offline_comparison_and_clean_restore(self):
        repo = self.detached()
        args = ('case.json', 'release.zip', '--baseline', 'old.zip', '--expected-id', self.pin)
        report = recipient(repo, *args)
        self.assertEqual(report['receipt_sha256'], digest((repo / 'case.json').read_bytes()))
        self.assertFalse((repo / '.publication-local').exists())
        self.assertIsNone(report['restored'])
        first, second = report['items']
        self.assertEqual((first['article'], first['disposition'], first['baseline']['status'], first['closing']['status']),
                         (FIRST, 'accept', 'observed', 'not-observed'))
        self.assertEqual((second['article'], second['disposition'], second['baseline']['status'], second['closing']['status']),
                         (SECOND, 'confirm-withdrawal', 'observed', 'withdrawn'))
        self.assertIn('require-cited', recipient(repo, *args, '--require-cited', '--restore', 'strict', succeed=False))
        self.assertFalse((repo / 'strict').exists())
        restored = recipient(repo, *args, '--restore', 'delivered')
        self.assertEqual(restored['items'], report['items'])
        with zipfile.ZipFile(repo / 'old.zip') as base, zipfile.ZipFile(repo / 'release.zip') as closing:
            for archive, side in ((base, 'baseline'), (closing, 'closing')):
                self.assertEqual(report[side + '_source']['sha256'], digest(archive.read('support.txt')))
                self.assertEqual(first[side]['article_sha256'], digest(archive.read(FIRST)))
            actual = {(p.relative_to(repo / 'delivered').as_posix()): p.read_bytes()
                      for p in (repo / 'delivered').rglob('*') if p.is_file()}
            self.assertEqual(actual, {n: closing.read(n) for n in closing.namelist()})
        self.assertNotIn(SECOND, actual)
        self.assertNotIn(b'PRIVATE_CASE', (repo / 'case.json').read_bytes())
        self.assertNotIn('PRIVATE_CASE', json.dumps(restored))

    def test_checklist_verifies_two_issued_cases_before_one_restore(self):
        author = self.root / 'author'
        shutil.copytree(self.fixture, author)
        (author / 'template' / FIRST).write_bytes(b'# Dispatch\n\n[First](/support.txt) and [second](/other.txt).\n')
        revision = cli(author, 'stage')
        cases = []
        for source in ('support.txt', 'other.txt'):
            args = ('citation-case', revision['revision'], '--against', 1, '--source', source, '--article', FIRST)
            identifier = cli(author, *args)['case_id']
            cli(author, *args, '--open', identifier)
            cases.append(identifier)
        (author / 'template' / FIRST).write_bytes(b'# Dispatch\n\n[First](/support.txt) only.\n')
        revision = cli(author, 'stage')
        for identifier in cases:
            dispositions(author, revision, identifier, {FIRST: 'accept'})
        approve(author, revision, 'complete.zip')
        desk = self.root / 'custodian'
        desk.mkdir()
        shutil.copytree(ROOT / 'scripts', desk / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        for name in ('complete.zip', 'old.zip'):
            shutil.copyfile(author / name, desk / name)
        inputs = []
        for i, case in enumerate(cases):
            name = f'case-{i}.json'
            result = cli(author, 'citation-release', revision['revision'], case, 'complete.zip', name, '--baseline', 'old.zip')
            shutil.copyfile(author / name, desk / name)
            inputs.append(['--case', result['receipt_sha256'], name, 'old.zip'])
        order = {'format': 'site-citation-delivery/1', 'release_manifest': revision['digest'],
                 'cases': [{'receipt_sha256': entry[1], 'require_cited': i == 0} for i, entry in enumerate(inputs)]}

        def check(checklist, pairs, destination, ok):
            data = json.dumps(checklist).encode()
            (desk / 'order.json').write_bytes(data)
            command = [sys.executable, 'scripts/publication_evidence.py', 'citation-delivery', 'order.json',
                       'complete.zip', '--expected-id', digest(data), '--restore', destination]
            result = subprocess.run(command + [arg for entry in pairs for arg in entry], cwd=desk,
                                    text=True, capture_output=True, timeout=90)
            self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
            return json.loads(result.stdout) if ok else result.stderr

        strict = dict(order, cases=[dict(row, require_cited=True) for row in order['cases']])
        self.assertIn('require-cited', check(strict, inputs, 'held', False))
        check(order, inputs[:1], 'held', False)
        check(order, [inputs[0], inputs[0]], 'held', False)
        check(order, [inputs[0], inputs[1][:-1] + ['complete.zip']], 'held', False)
        check(dict(order, cases=[order['cases'][0]] * 2), inputs, 'held', False)
        self.assertFalse((desk / 'held').exists())
        report = check(order, list(reversed(inputs)), 'accepted', True)
        self.assertEqual([row['case_id'] for row in report['cases']], cases)
        self.assertEqual([row['items'][0]['closing']['status'] for row in report['cases']], ['observed', 'not-observed'])
        with zipfile.ZipFile(desk / 'complete.zip') as archive:
            actual = {p.relative_to(desk / 'accepted').as_posix(): p.read_bytes()
                      for p in (desk / 'accepted').rglob('*') if p.is_file()}
            self.assertEqual(actual, {n: archive.read(n) for n in archive.namelist()})
        check(order, inputs, 'accepted', False)
        self.assertFalse((desk / '.publication-local').exists())

        def packet(cwd, verb, args, ok=True):
            cmd = [sys.executable, 'scripts/publication_evidence.py', verb, *args]
            result = subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, timeout=90)
            self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            return json.loads(result.stdout) if ok else result.stderr

        pin = digest((desk / 'order.json').read_bytes())
        groups = [arg for entry in inputs for arg in entry]
        args = ['order.json', 'complete.zip', 'transfer', '--expected-id', pin]
        (desk / 'unrelated-private-note').write_text('PRIVATE_NOTE')
        # Even an alternate copy of the shared baseline has to identify the right archive.
        packet(desk, 'citation-pack', args + groups[:-1] + ['complete.zip'], False)
        self.assertFalse((desk / 'transfer').exists())
        strict_data = json.dumps(strict).encode()
        (desk / 'strict.json').write_bytes(strict_data)
        strict_args = ['strict.json', 'complete.zip', 'held-transfer', '--expected-id', digest(strict_data)]
        self.assertIn('require-cited', packet(desk, 'citation-pack', strict_args + groups, False))
        self.assertFalse((desk / 'held-transfer').exists())
        built = packet(desk, 'citation-pack', args + groups)
        self.assertEqual((built['cases'], built['baseline_archives'], built['packet_files']), (2, 1, 5))
        packet(desk, 'citation-pack', args + groups, False)
        separate = self.root / 'receiving-machine'
        separate.mkdir()
        shutil.copytree(ROOT / 'scripts', separate / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(desk / 'transfer', separate / 'parcel')
        bundle = separate / 'parcel'
        inventory = {p.relative_to(bundle).as_posix(): p.read_bytes() for p in bundle.rglob('*') if p.is_file()}
        self.assertNotIn('unrelated-private-note', inventory)
        verify = ['parcel', '--expected-id', pin, '--restore', 'release']
        item = bundle / 'receipts' / (inputs[0][1] + '.json')
        item.unlink()
        packet(separate, 'citation-open', verify, False)
        self.assertFalse((separate / 'release').exists())
        item.write_bytes(inventory[item.relative_to(bundle).as_posix()])
        extra = bundle / 'unlisted'
        extra.write_text('local note')
        packet(separate, 'citation-open', verify, False)
        self.assertFalse((separate / 'release').exists())
        extra.unlink()
        opened = packet(separate, 'citation-open', verify)
        self.assertEqual(opened['cases'], report['cases'])
        restored = {p.relative_to(separate / 'release').as_posix(): p.read_bytes()
                    for p in (separate / 'release').rglob('*') if p.is_file()}
        self.assertEqual(restored, actual)
        packet(separate, 'citation-open', verify, False)
        self.assertEqual(inventory, {p.relative_to(bundle).as_posix(): p.read_bytes()
                                    for p in bundle.rglob('*') if p.is_file()})

    def test_wrong_or_inconsistent_evidence_has_no_output_and_retry_recovers(self):
        repo = self.detached()
        args = ['case.json', 'release.zip', '--baseline', 'old.zip', '--expected-id', self.pin, '--restore', 'out']
        for position, wrong in ((1, 'old.zip'), (3, 'release.zip'), (5, '0' * 64)):
            bad = args.copy()
            bad[position] = wrong
            recipient(repo, *bad, succeed=False)
            self.assertFalse((repo / 'out').exists())
        original = (repo / 'case.json').read_bytes()
        for field, value in (('disposition', 'confirm-withdrawal'), ('article_sha256', '1' * 64), ('operator', 'extra')):
            forged = json.loads(original)
            forged['items'][0][field] = value
            data = json.dumps(forged).encode('ascii')
            (repo / 'case.json').write_bytes(data)
            args[5] = digest(data)
            recipient(repo, *args, succeed=False)
            self.assertFalse((repo / 'out').exists())
        (repo / 'case.json').write_bytes(original)
        args[5] = self.pin
        (repo / 'out').mkdir()
        (repo / 'out' / 'keeper').write_bytes(b'keep')
        recipient(repo, *args, succeed=False)
        self.assertEqual((repo / 'out' / 'keeper').read_bytes(), b'keep')
        args[-1] = 'recovered'
        self.assertTrue(recipient(repo, *args)['restored'])
        self.assertTrue((repo / 'recovered' / FIRST).is_file())

    def test_issuer_checks_both_archives_private_destinations_and_historical_state(self):
        repo = self.root / 'author'
        shutil.copytree(self.fixture, repo)
        def export(*args, fail=None):
            return cli(repo, *self.export, *args, fail=fail)
        export('wrong.json', '--baseline', 'release.zip', fail='expected candidate ID')
        self.assertFalse((repo / 'wrong.json').exists())
        export('template/private.json', '--baseline', 'old.zip', fail='away from repository sources')
        cli(repo, 'citation-release', 2, self.case, 'new.zip', 'wrong.json', '--baseline', 'old.zip',
            fail='exact revision')
        cli(repo, 'decide', self.closing['revision'], 'request-changes', '--digest', self.closing['digest'],
            '--reviewer', 'private editor', '--reason', 'Pause release')
        export('revoked.json', '--baseline', 'old.zip', fail='request for changes')
        self.assertFalse((repo / 'revoked.json').exists())
        cli(repo, 'decide', self.closing['revision'], 'approve', '--digest', self.closing['digest'],
            '--reviewer', 'private editor', '--reason', 'Checked again')
        (repo / 'template/other.txt').write_bytes(b'Later unrelated release.\n')
        cli(repo, 'stage')
        self.assertEqual(export('later.json', '--baseline', 'old.zip')['receipt_sha256'], self.pin)

    def test_custodian_requires_an_observed_citation_before_restoring(self):
        repo = self.root / 'publisher'
        shutil.copytree(self.fixture, repo)
        (repo / 'template' / FIRST).write_bytes(
            b'# Dispatch\n\n[See the source](/support.txt) and [query](/support.txt?v=1).\n')
        rev = cli(repo, 'stage')
        options = ('citation-case', rev['revision'], '--against', 1, '--source', 'support.txt')
        case = cli(repo, *options)['case_id']
        cli(repo, *options, '--open', case)
        dispositions(repo, rev, case, {FIRST: 'accept'})
        approve(repo, rev, 'supported.zip')
        receipt = cli(repo, 'citation-release', rev['revision'], case, 'supported.zip', 'supported.json',
                      '--baseline', 'old.zip')
        custodian = self.root / 'custodian'
        custodian.mkdir()
        shutil.copytree(ROOT / 'scripts', custodian / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        for n in ('old.zip', 'supported.zip', 'supported.json'):
            shutil.copyfile(repo / n, custodian / n)
        report = recipient(custodian, 'supported.json', 'supported.zip', '--baseline', 'old.zip', '--expected-id',
                           receipt['receipt_sha256'], '--require-cited', '--restore', 'accepted')
        self.assertEqual(report['items'][0]['closing']['status'], 'observed')
        self.assertFalse(report['items'][0]['closing']['complete_local_inventory'])
        self.assertEqual((custodian / 'accepted/support.txt').read_bytes(), b'Revised finding.\n')

    def test_html_only_acceptance_cannot_be_mistaken_for_an_observed_citation(self):
        repo = self.detached()
        # A custodian can receive a structurally valid archive from another producer.
        # Model its own issuer's claim; the ordinary site gate requires Markdown twins.
        tree = repo / 'separate-producer'
        restore_bundle(repo / 'release.zip', tree, self.closing['digest'])
        (tree / FIRST).unlink()
        html = FIRST[:-3] + '.html'
        (tree / html).write_bytes(b'<article><a href="/support.txt">Source</a></article>')
        inventory(tree, {'DOMAIN': 'yourname.com', 'LAST_UPDATED': '2026-01-01'})
        release_id = digest((tree / MANIFEST).read_bytes())
        create_bundle(tree, repo / 'companion.zip', release_id)
        payload = json.loads((repo / 'case.json').read_bytes())
        payload['release_manifest'] = release_id
        payload['items'][0].update(article_sha256=None, companion_sha256=digest((tree / html).read_bytes()))
        data = json.dumps(payload).encode('ascii')
        (repo / 'companion.json').write_bytes(data)
        args = ('companion.json', 'companion.zip', '--baseline', 'old.zip', '--expected-id', digest(data))
        result = recipient(repo, *args)
        final = result['items'][0]['closing']
        self.assertEqual(final['status'], 'incomplete')
        self.assertIsNone(final['article_sha256'])
        self.assertTrue(final['companion_sha256'])
        self.assertFalse(final['complete_local_inventory'])
        self.assertIn('require-cited', recipient(repo, *args, '--require-cited', '--restore', 'held', succeed=False))
        self.assertFalse((repo / 'held').exists())

    def test_intermediate_only_article_stays_private(self):
        repo = self.root / 'author'
        shutil.copytree(self.fixture, repo)
        hidden = 'writing/intermediate-only.md'
        (repo / 'template' / hidden).write_bytes(b'# Interim\n\n[Support](/support.txt)\n')
        issued = cli(repo, 'stage')
        options = ('citation-case', issued['revision'], '--source', 'support.txt', '--against', 1, '--article', hidden)
        case = cli(repo, *options)['case_id']
        cli(repo, *options, '--open', case)
        cli(repo, 'citation-release', issued['revision'], case, 'release.zip', 'pending.json', '--baseline', 'old.zip',
            fail='open')
        self.assertFalse((repo / 'pending.json').exists())
        (repo / 'template' / hidden).unlink()
        closed = cli(repo, 'stage')
        dispositions(repo, closed, case, {hidden: 'confirm-withdrawal'})
        approve(repo, closed, 'closing.zip')
        call = subprocess.run([sys.executable, 'scripts/publication.py', 'citation-release', str(closed['revision']),
                               case, 'closing.zip', 'hidden.json', '--baseline', 'old.zip'], cwd=repo,
                              text=True, capture_output=True, timeout=90)
        self.assertNotEqual(call.returncode, 0)
        self.assertNotIn('Traceback', call.stderr)
        self.assertFalse((repo / 'hidden.json').exists())


if __name__ == '__main__':
    unittest.main()
