"""Mechanical evidence for a narrowly selected text substitution."""
import hashlib
import json
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from correction_compare import assess, comparison
from editorial_diff import editorial_report
from review_reply import make_anchors


class PassageTests(unittest.TestCase):
    def setUp(self):
        self.old = ['Scope', 'Verify the interval.', 'We review weekly.', 'Author notes', 'Footer']

    def test_genuine_replacement_inside_a_longer_quote(self):
        new = self.old.copy()
        new[2] = 'We review monthly.'
        proof = assess(self.old, new, 2, 3, 'review weekly')
        self.assertEqual(proof['status'], 'substituted')
        self.assertEqual(proof['replacement_tokens'], ['monthly'])
        self.assertEqual(proof['after']['lines'], ['We review monthly.'])

    def test_retained_moved_duplicated_and_adjacent_edits(self):
        for evaluated in (
            self.old, ['New heading', *self.old], [*self.old, 'Unrelated change.'],
            [*self.old[:2], 'We review monthly.', *self.old[3:], 'Legacy frequency: WEEKLY.'],
            ['We review WEEKLY.', *self.old[:2], *self.old[3:]],
            [*self.old[:2], 'We meet weekly.', *self.old[3:]],
        ):
            with self.subTest(evaluated=evaluated):
                self.assertEqual(assess(self.old, evaluated, 2, 3, 'weekly')['status'], 'retained')
        old = [*self.old, 'Other weekly claim.']
        self.assertEqual(assess(old, ['Scope', 'Monthly'], 2, 3, 'weekly')['status'], 'ambiguous')

    def test_deleted_cross_boundary_and_no_local_context(self):
        self.assertEqual(assess(self.old, self.old[:2] + self.old[3:], 2, 3, 'weekly')['status'], 'removed')
        self.assertEqual(assess(self.old, ['Completely new text'], 2, 3, 'weekly')['status'], 'unverified')
        self.assertEqual(assess(['weekly'], ['monthly'], 0, 1, 'weekly')['status'], 'unverified')
        self.assertEqual(assess(self.old, self.old[:2] + ['We review.'] + self.old[3:], 2, 3, 'weekly')['status'],
                         'unverified')
        with self.assertRaisesRegex(ValueError, 'exactly once'):
            assess(self.old, self.old, 2, 3, 'never mentioned')

    def test_static_html_and_preexisting_before_side_edit(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        work = Path(temp.name)
        path = 'notice.html'
        snapshots = {}
        def make(number, markup):
            root = work / str(number)
            root.mkdir()
            data = markup.encode('utf-8')
            (root / path).write_bytes(data)
            files = {path: {'path': path, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}}
            snapshots[number] = (hashlib.sha256(str(number).encode()).hexdigest(), files, root)
        make(1, '<h1>Notice</h1><p>The old term was annual.</p><p>Contact office.</p>')
        page = '<h1>Notice</h1><p>The new term is weekly.</p><p>Contact office.</p>'
        make(2, page)
        make(3, page + '<script>quarterly</script>')
        make(4, page.replace('weekly', 'quarterly'))
        report = editorial_report(snapshots[1][2], snapshots[1][1], snapshots[2][2], snapshots[2][1])
        anchors = make_anchors(report)
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript('CREATE TABLE review_findings(id,anchor,response); '
                         'CREATE TABLE review_responses(digest,request); '
                         'CREATE TABLE review_requests(digest,anchors,revision,baseline);')
        db.execute('INSERT INTO review_requests VALUES(?,?,2,1)', ('request', json.dumps(anchors)))
        db.execute("INSERT INTO review_responses VALUES('reply','request')")
        for fid, side in ((1, 'before'), (2, 'after')):
            target = next(a for a in anchors if a['side'] == side)
            db.execute("INSERT INTO review_findings VALUES(?,?,'reply')", (fid, target['id']))
        def check(fid, quote, on):
            args = SimpleNamespace(finding=fid, revision=2, on=on, digest=snapshots[on][0], lines='2:2', quote=quote)
            return comparison(db, args, snapshots.__getitem__)
        self.assertEqual(check(1, 'annual', 4)['status'], 'baseline_only')
        self.assertEqual(check(2, 'weekly', 3)['status'], 'retained')
        self.assertEqual(check(2, 'weekly', 4)['status'], 'substituted')
        (snapshots[4][2] / path).write_text('tampered', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'snapshot file changed'):
            check(2, 'weekly', 4)
