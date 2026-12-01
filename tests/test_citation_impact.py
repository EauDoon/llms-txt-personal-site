"""Trace real articles to independently hashed public sources across revisions and portable ZIPs."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_article_rescue import approve, cli
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import citation_impact


class CitationTests(unittest.TestCase):
    article = 'writing/dispatch.md'

    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        cls.fixture = Path(work.name)
        for n in ('scripts', 'template'):
            shutil.copytree(ROOT / n, cls.fixture / n, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(ROOT / 'site.config.example.json', cls.fixture / 'site.config.json')
        template = cls.fixture / 'template'
        (template / 'support.txt').write_bytes(b'Initial finding.\n')
        (template / 'other.txt').write_bytes(b'Original unrelated data.\n')
        (template / cls.article).write_text(
            '# Dispatch\n\n[First](../support.txt) and [again](https://YOURNAME.COM:443/support.txt#appendix).\n'
            '\n`[example](../other.txt)`\n\n<!-- [guide](../other.txt) -->\n\n'
            '```\n[example](../other.txt)\n```\n\n[External](https://private-test.example/data?redacted=1)\n',
            encoding='utf-8')
        (template / 'writing/second.md').write_text('# Second\n\n[Same evidence](/support.txt)\n', encoding='utf-8')
        cls.old = cli(cls.fixture, 'stage')
        approve(cls.fixture, cls.old, 'old.zip')
        (template / 'support.txt').write_bytes(b'Revised finding.\n')
        (template / 'other.txt').write_bytes(b'New unrelated data.\n')
        cls.new = cli(cls.fixture, 'stage')
        approve(cls.fixture, cls.new, 'new.zip')
        cls.receipt = cli(cls.fixture, 'evidence', cls.new['revision'], 'receipt.json', '--against', cls.old['revision'])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / 'author'
        shutil.copytree(self.fixture, self.repo)

    def report(self, *extra):
        return cli(self.repo, 'citation-impact', self.new['revision'], '--against', self.old['revision'], *extra)

    def test_changed_sources_find_readers_and_replay_after_source_loss(self):
        overview = self.report()
        self.assertEqual([r['source'] for r in overview['sources']], ['support.txt'])
        focus = self.report('--source', 'support.txt')
        row = focus['sources'][0]
        self.assertEqual(row['articles'], [self.article, 'writing/second.md'])
        self.assertEqual(row['state'], 'changed')
        self.assertIn('Initial finding.', row['wording']['hunks'][0]['before_lines'])
        self.assertIn('Revised finding.', row['wording']['hunks'][0]['after_lines'])
        self.assertNotIn('private-test', json.dumps(focus))
        self.assertEqual(self.report('--source', 'other.txt')['sources'], [])
        self.assertEqual(self.report('--article', self.article)['sources'][0]['articles'], [self.article])
        for archive, field in [('old.zip', 'before_sha256'), ('new.zip', 'after_sha256')]:
            with zipfile.ZipFile(self.repo / archive) as z:
                self.assertEqual(row[field], hashlib.sha256(z.read('support.txt')).hexdigest())
        # A materialized frozen source can be damaged while its innocent-looking manifest stays intact.
        baseline = self.repo / '.publication-local/candidates' / self.old['digest']
        (baseline / 'support.txt').write_bytes(b'Wrong contents!!\n')
        cli(self.repo, 'citation-impact', self.new['revision'], '--against', self.old['revision'], fail='frozen candidate files changed')
        cli(self.repo, 'recover', self.old['revision'], 'old.zip')
        self.assertEqual(self.report('--source', 'support.txt'), focus)
        # Final recipient holds the two bundles, original receipt & pin, and tools only.
        shutil.rmtree(self.repo / 'template')
        shutil.rmtree(self.repo / '.publication-local')
        (self.repo / 'site.config.json').unlink()
        def portable(path):
            return subprocess.run([sys.executable, 'scripts/publication_evidence.py', 'citation-impact', 'receipt.json',
                                   'new.zip', '--baseline', path, '--expected-id', self.receipt['receipt_sha256'],
                                   '--source', 'support.txt'], cwd=self.repo, capture_output=True, text=True, timeout=60)
        wrong = portable('new.zip')
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn('expected candidate ID', wrong.stderr)
        actual = portable('old.zip')
        self.assertEqual(actual.returncode, 0, actual.stderr)
        self.assertEqual(json.loads(actual.stdout), focus)

    def test_reversion_clears_byte_impact_and_rescue_identifies_silent_citation_drift(self):
        (self.repo / 'template' / self.article).unlink()
        withdrawn = cli(self.repo, 'stage')
        plan = cli(self.repo, 'rescue-article', withdrawn['revision'], 'old.zip', 'dispatch', '--digest', withdrawn['digest'],
                   '--archive-id', self.old['digest'])
        row = plan['citation_impact']['sources'][0]
        self.assertEqual((row['source'], row['state'], row['articles']), ('support.txt', 'changed', [self.article]))
        self.assertEqual(plan['promotion_preview']['status'], 'review required')  # legacy article lacks editorial metadata
        (self.repo / 'template/support.txt').write_bytes(b'Initial finding.\n')
        restored = cli(self.repo, 'stage')
        report = cli(self.repo, 'citation-impact', restored['revision'], '--against', self.old['revision'], '--source', 'support.txt')
        self.assertEqual(report['sources_needing_review'], 0)
        self.assertEqual(report['sources'][0]['state'], 'unchanged')
        self.assertEqual(report['sources'][0]['articles'], ['writing/second.md'])

    def test_coverage_and_url_resolution_are_conservative(self):
        name = self.article
        site = 'https://yourname.com/'
        self.assertEqual(citation_impact.public_target('../a%2520b.pdf#page=1', site, name), ('local', 'a%20b.pdf'))
        self.assertEqual(citation_impact.public_target('../a%20b.pdf', site, name), ('local', 'a b.pdf'))
        self.assertEqual(citation_impact.public_target('#section', site, name), ('self', None))
        self.assertEqual(citation_impact.public_target('../x?q=1', site, name), ('query', None))
        self.assertEqual(citation_impact.public_target('/%2e%2e/other', site, name), ('unresolved', None))
        file = self.repo / 'template' / name
        file.write_text('# Dispatch\n\n[Versioned](../support.txt?rev=123)\n', encoding='utf-8')
        current = cli(self.repo, 'stage')
        query = cli(self.repo, 'citation-impact', current['revision'], '--against', self.old['revision'], '--article', name)
        self.assertFalse(query['complete_local_inventory'])
        self.assertEqual(query['coverage']['query'], 1)
        self.assertEqual(query['sources'], [])
        file.write_text('# Dispatch\n\n' + '\n'.join(f'[Source {i}](../support.txt)' for i in range(260)), encoding='utf-8')
        bounded = cli(self.repo, 'stage')
        capped = cli(self.repo, 'citation-impact', bounded['revision'], '--against', self.old['revision'], '--article', name)
        self.assertFalse(capped['complete_local_inventory'])
        self.assertEqual(capped['coverage']['links_omitted'], 4)
        self.assertEqual(capped['sources'][0]['articles'], [name])

    def test_missing_or_added_source_and_image_with_bounded_scan(self):
        root = self.repo / '.publication-local/candidates' / self.new['digest']
        def record(name):
            raw = (root / name).read_bytes()
            return {'path': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
        (root / self.article).write_text('# Test\n\n![Figure](/figure.png)\n', encoding='utf-8')
        (root / 'figure.png').write_bytes(b'picture')
        before = {p: record(p) for p in ('content-manifest.json', self.article, 'figure.png')}
        after = dict(before)
        del after['figure.png']
        missing = citation_impact.report(root, before, root, after)
        self.assertEqual(missing['sources'][0]['state'], 'removed')
        added = citation_impact.report(root, after, root, before, source='figure.png')
        self.assertEqual(added['sources'][0]['state'], 'added')
        self.assertIn('byte evidence', added['sources'][0]['wording']['omission'])
        with patch.object(citation_impact, 'MAX_PAGE_BYTES', 2):
            partial = citation_impact.report(root, before, root, after)
        self.assertFalse(partial['complete_local_inventory'])
        self.assertEqual(partial['coverage']['articles_omitted'], 1)
        self.assertEqual(partial['sources_needing_review'], 0)


if __name__ == '__main__':
    unittest.main()
