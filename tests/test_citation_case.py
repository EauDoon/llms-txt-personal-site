"""Operator actions on observed source changes across real revision and export boundaries."""
import concurrent.futures
import hashlib
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
import zipfile

from test_article_rescue import cli
import test_citation_impact as fixtures


class CitationCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CitationTests.setUpClass()
        cls.addClassCleanup(fixtures.CitationTests.doClassCleanups)
        cls.fixture = fixtures.CitationTests.fixture
        cls.latest = fixtures.CitationTests.new
        cls.old = fixtures.CitationTests.old

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / 'author'
        shutil.copytree(self.fixture, self.repo)
        self.a = 'writing/dispatch.md'
        self.b = 'writing/second.md'
        self.cmd = ('citation-case', self.latest['revision'], '--against', self.old['revision'], '--source', 'support.txt')
        self.preview = cli(self.repo, *self.cmd)
        self.case = self.preview['case_id']

    def open(self):
        return cli(self.repo, *self.cmd, '--open', self.case)

    def work(self, rev, *extra):
        return cli(self.repo, 'citation-work', rev['revision'], '--case', self.case, *extra)

    def decide(self, rev, article, disposition, token, reason='private citation rationale', fail=None):
        return cli(self.repo, 'citation-decide', rev['revision'], self.case, article, disposition, '--expected', token,
                   '--operator', 'private citation editor', '--reason', reason, fail=fail)

    def approve(self, rev, fail=None):
        return cli(self.repo, 'decide', rev['revision'], 'approve', '--digest', rev['digest'],
                   '--reviewer', 'release operator', '--reason', 'Checked the current release.', fail=fail)

    def test_prior_approval_cannot_release_and_two_items_require_separate_decisions(self):
        self.assertEqual(set(self.preview['articles']), {self.a, self.b})
        cli(self.repo, *self.cmd, '--open', '0' * 64, fail='case ID differs')
        self.assertEqual(cli(self.repo, 'citation-work', 2)['active'], [])
        self.assertEqual(self.open()['status'], 'opened')
        self.assertEqual(self.open()['status'], 'already open')
        cli(self.repo, 'bundle', 2, 'early.zip', fail='fresh operator approval')
        first, second = self.work(self.latest)['items']
        with zipfile.ZipFile(self.repo / 'new.zip') as z:
            for item in (first, second):
                for path, key in ((item['article'], 'article_sha256'), ('support.txt', 'source_sha256'),
                                  (item['article'][:-3] + '.html', 'companion_sha256')):
                    self.assertEqual(item['evidence'][key], hashlib.sha256(z.read(path)).hexdigest())
        focus = self.work(self.latest, '--article', self.a)
        self.assertIn('Revised finding.', focus['supporting_wording']['hunks'][0]['after_lines'])
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.decide(self.latest, self.a, 'accept', first['review_token']), range(2)))
        self.assertEqual({r['status'] for r in results}, {'already recorded', 'recorded'})
        self.decide(self.latest, self.b, 'accept', first['review_token'], fail='stale')
        self.decide(self.latest, self.b, 'confirm-withdrawal', second['review_token'], fail='both public article paths')
        self.decide(self.latest, self.b, 'request-changes', second['review_token'])
        self.decide(self.latest, self.b, 'accept', second['review_token'], fail='stale')
        self.approve(self.latest, fail='unresolved')
        cli(self.repo, 'bundle', 2, 'early.zip', fail='fresh operator approval')
        current_b = self.work(self.latest)['items'][1]
        self.decide(self.latest, self.b, 'accept', current_b['review_token'], reason='Verified the unchanged wording.')
        self.assertEqual(self.work(self.latest)['pending'], 0)
        cli(self.repo, 'bundle', 2, 'early.zip', fail='fresh operator approval')
        self.approve(self.latest)
        self.assertEqual(self.open()['status'], 'already sealed')
        sealed = self.work(self.latest)
        self.assertEqual(sealed['status'], 'sealed')
        self.assertEqual([d['decision'] for d in sealed['items'][1]['history']], ['request-changes', 'accept'])
        cli(self.repo, 'bundle', 2, 'sealed.zip')
        self.assertEqual((self.repo / 'sealed.zip').read_bytes(), (self.repo / 'new.zip').read_bytes())
        cli(self.repo, 'evidence', 2, 'portable.json', '--against', 1)
        self.assertNotIn(b'private citation', (self.repo / 'portable.json').read_bytes())
        cli(self.repo, 'decide', 2, 'request-changes', '--digest', self.latest['digest'], '--reviewer', 'editor', '--reason', 'Pause')
        cli(self.repo, 'bundle', 2, 'declined.zip', fail='requires operator approval')

    def test_restage_invalidates_changed_evidence_and_records_withdrawal(self):
        self.open()
        a, b = self.work(self.latest)['items']
        self.decide(self.latest, self.a, 'accept', a['review_token'])
        self.decide(self.latest, self.b, 'request-changes', b['review_token'])
        change = self.repo / 'template/other.txt'
        change.write_bytes(b'Another unrelated edit.\n')
        r3 = cli(self.repo, 'stage')
        self.assertEqual([i['state'] for i in self.work(r3)['items']], ['accept', 'request-changes'])
        self.approve(r3, fail='unresolved')
        cli(self.repo, 'bundle', 3, 'held.zip', fail='requires operator approval')
        self.decide(r3, self.b, 'accept', b['review_token'], fail='stale')
        (self.repo / 'template/support.txt').write_bytes(b'Further evidence.\n')
        (self.repo / 'template' / self.b).unlink()
        r4 = cli(self.repo, 'stage')
        a4, b4 = self.work(r4)['items']
        self.assertEqual([a4['state'], b4['state']], ['evidence changed', 'evidence changed'])
        self.decide(r4, self.b, 'accept', b4['review_token'], fail='confirm withdrawal')
        self.decide(r4, self.b, 'confirm-withdrawal', b4['review_token'])
        self.approve(r4, fail='unresolved')
        self.decide(r4, self.a, 'accept', a4['review_token'])
        self.approve(r4)
        cli(self.repo, 'bundle', 4, 'closed.zip')
        with zipfile.ZipFile(self.repo / 'closed.zip') as z:
            self.assertNotIn(self.b, z.namelist())
            self.assertNotIn(self.b[:-3] + '.html', z.namelist())
            self.assertEqual(z.read('support.txt'), b'Further evidence.\n')
        change.write_bytes(b'Later unrelated edit.\n')
        r5 = cli(self.repo, 'stage')
        self.assertEqual(self.work(r5)['evaluated_revision'], 4)
        self.assertEqual(self.work(r4)['closing_approval']['revision'], 4)
        self.assertEqual(self.work(r5)['closing_approval']['reviewer'], 'release operator')
        self.assertEqual(cli(self.repo, 'citation-work', 5)['active'], [])

    def test_article_amendment_and_multiple_cases_seal_only_after_all_ready(self):
        self.open()
        scoped = (*self.cmd, '--article', self.a)
        another = cli(self.repo, *scoped)['case_id']
        cli(self.repo, *scoped, '--open', another)
        for item in self.work(self.latest)['items']:
            self.decide(self.latest, item['article'], 'accept', item['review_token'])
        self.approve(self.latest, fail='unresolved')
        self.assertEqual(len(cli(self.repo, 'citation-work', 2)['active']), 2)
        path = self.repo / 'template' / self.a
        path.write_bytes(path.read_bytes() + b'\nUpdated article assessment.\n')
        amended = cli(self.repo, 'stage')
        focused = self.work(amended, '--article', self.a)
        self.assertEqual(focused['items'][0]['state'], 'evidence changed')
        self.assertIn('Updated article assessment.', focused['article_wording']['hunks'][-1]['after_lines'])
        self.decide(amended, self.a, 'accept', focused['items'][0]['review_token'])
        scoped_item = cli(self.repo, 'citation-work', amended['revision'], '--case', another)['items'][0]
        cli(self.repo, 'citation-decide', amended['revision'], another, self.a, 'accept',
            '--expected', scoped_item['review_token'], '--operator', 'another editor', '--reason', 'Reviewed amendment.')
        self.approve(amended)
        work = cli(self.repo, 'citation-work', amended['revision'])
        self.assertEqual(work['active'], [])
        self.assertEqual({c['id'] for c in work['sealed']}, {self.case, another})

    def test_private_backup_recovery_tamper_and_frozen_support_repair(self):
        # A V2.7 database has no case tables. The normal CLI adds them on use.
        with closing(sqlite3.connect(self.repo / '.publication-local/history.sqlite3')) as db, db:
            db.execute('DROP TABLE citation_actions')
            db.execute('DROP TABLE citation_cases')
        self.open()
        a, _ = self.work(self.latest)['items']
        self.decide(self.latest, self.a, 'accept', a['review_token'])
        state = self.repo / '.publication-local'
        shutil.copytree(state, self.root / 'backup')
        with closing(sqlite3.connect(state / 'history.sqlite3')) as db, db:
            db.execute("UPDATE citation_actions SET record=replace(record,'private citation rationale','changed note')")
        cli(self.repo, 'citation-work', 2, '--case', self.case, fail='differs from its receipt')
        self.approve(self.latest, fail='differs from its receipt')
        state.rename(self.root / 'damaged-private-state')
        shutil.copytree(self.root / 'backup', state)
        (state / 'candidates' / self.latest['digest'] / 'support.txt').write_bytes(b'False support.\n')
        cli(self.repo, 'citation-work', 2, '--case', self.case, fail='frozen candidate files changed')
        cli(self.repo, 'recover', 2, 'new.zip')
        a, b = self.work(self.latest)['items']
        self.assertEqual(a['state'], 'accept')
        self.assertEqual(b['state'], 'pending')
        self.decide(self.latest, self.b, 'accept', b['review_token'])
        self.approve(self.latest)
        cli(self.repo, 'bundle', 2, 'recovered.zip')
        self.assertEqual((self.repo / 'recovered.zip').read_bytes(), (self.repo / 'new.zip').read_bytes())


if __name__ == '__main__':
    unittest.main()
