"""Exercise local review, portable replay and frozen candidate recovery in real processes."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class EvidenceWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ('scripts', 'template'):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(ROOT / 'site.config.example.json', self.root / 'site.config.json')
        self.operator = 'synthetic-private-reviewer'
        self.note = 'synthetic-private-reason'

    def run_cli(self, *args, script='publication.py', fail=None, text=False):
        done = subprocess.run([sys.executable, str(self.root / 'scripts' / script), *map(str, args)],
                              cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=60)
        if fail:
            self.assertNotEqual(done.returncode, 0)
            self.assertIn(fail, done.stderr)
            self.assertNotIn('Traceback', done.stderr)
        else:
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout if text else json.loads(done.stdout)

    def approve(self, revision):
        for verdict in ('request-changes', 'approve'):
            self.run_cli('decide', revision['revision'], verdict, '--digest', revision['digest'],
                         '--reviewer', self.operator, '--reason', self.note)
        self.run_cli('bundle', revision['revision'], 'r%d.zip' % revision['revision'])

    def test_public_words_portable_receipt_and_wrong_or_damaged_inputs(self):
        first = self.run_cli('stage')
        self.approve(first)
        source = self.root / 'template/about.md'
        source.write_text(source.read_text(encoding='utf-8') + '\nReviewed sentence number two.\n', encoding='utf-8')
        private = self.root / 'template/writing/private.md'
        private.write_text('<!--\nstatus: draft\n-->\n# Draft sentinel\nUnshared.', encoding='utf-8')
        second = self.run_cli('stage')
        self.approve(second)
        args = ('review', '2', '--path', 'about.md')
        local = self.run_cli(*args, '--json')
        self.assertIn('Reviewed sentence number two.', self.run_cli(*args, text=True))
        self.assertNotIn('Draft sentinel', json.dumps(local))
        exported = self.run_cli('evidence', '2', 'review.json')
        data = (self.root / 'review.json').read_bytes()
        expected = hashlib.sha256(data).hexdigest()
        self.assertEqual(exported['receipt_sha256'], expected)
        for private_value in (self.operator, self.note, 'private.md', 'Draft sentinel', 'Reviewed sentence', str(self.root)):
            self.assertNotIn(private_value, data.decode())
        offline = 'publication_evidence.py'
        # A portable replay must not consult local configuration or the review database.
        (self.root / '.publication-local').rename(self.root / 'saved-private-state')
        (self.root / 'site.config.json').unlink()
        argv = ('review.json', 'r2.zip', '--expected-id', expected)
        self.run_cli('verify', *argv, script=offline, fail='supply the receipt baseline')
        self.run_cli('verify', *argv, '--baseline', 'r2.zip', script=offline, fail='expected candidate ID')
        verified = self.run_cli('verify', *argv, '--baseline', 'r1.zip', script=offline)
        self.assertEqual(verified['verified_candidate'], second['digest'])
        self.assertEqual(verified['recorded_decisions'], {'approvals': 1, 'requests_for_changes': 1, 'latest': 'approve'})
        replay = self.run_cli('review', *argv, '--baseline', 'r1.zip', '--path', 'about.md', '--json', script=offline)
        self.assertEqual(local, replay)
        packet = self.root / 'review.json'
        packet.write_bytes(data + b' ')
        self.run_cli('verify', *argv, '--baseline', 'r1.zip', script=offline, fail='SHA-256 differs')
        wrong = json.loads(data)
        wrong['changes']['changed'] += 1
        packet.write_text(json.dumps(wrong), encoding='utf-8')
        digest = hashlib.sha256(packet.read_bytes()).hexdigest()
        self.run_cli('verify', 'review.json', 'r2.zip', '--baseline', 'r1.zip', '--expected-id', digest,
                     script=offline, fail='changes differ')

    def test_equal_bytes_have_distinct_gate_history(self):
        cfg = self.root / 'site.config.json'
        config = json.loads(cfg.read_text(encoding='utf-8'))
        config['LAST_UPDATED'] = '2000-01-01'
        cfg.write_text(json.dumps(config), encoding='utf-8')
        first = self.run_cli('stage')
        self.approve(first)
        rules = self.root / 'quality.local.json'
        for days in (7, 8):
            rules.write_text(json.dumps({'forbidden': ['private-rules-sentinel'],
                                         'freshness': {'max_age_days': days}}), encoding='utf-8')
            stage = self.run_cli('stage')
        self.assertEqual(stage['digest'], first['digest'])
        self.assertEqual(stage['revision'], 3)
        report = self.run_cli('review', 3, '--against', 2, '--json')
        self.assertEqual(report['gate'], {'before': 1, 'after': 1, 'changed': True})
        self.assertEqual(report['editorial']['changed_paths'], 0)
        self.assertNotEqual(self.run_cli('preview', 2)['warnings'], self.run_cli('preview', 3)['warnings'])
        self.run_cli('bundle', 3, 'unapproved.zip', fail='requires operator approval')
        receipt = self.run_cli('evidence', 3, 'gate.json')
        data = (self.root / 'gate.json').read_text()
        for value in ('private-rules-sentinel', 'day review limit', self.operator, self.note):
            self.assertNotIn(value, data)
        verified = self.run_cli('verify', 'gate.json', 'r1.zip', '--baseline', 'r1.zip',
                                '--expected-id', receipt['receipt_sha256'], script='publication_evidence.py')
        self.assertIsNone(verified['recorded_decisions']['latest'])

    def test_recover_keeps_approvals_and_quarantines_previous_bytes(self):
        first = self.run_cli('stage')
        self.approve(first)
        preview = self.run_cli('preview', 1)
        site = Path(preview['directory'])
        original = (site / 'index.html').read_bytes()
        (site / 'index.html').write_bytes(b'damaged')
        history = self.run_cli('history')
        self.run_cli('review', 1, fail='candidate files changed')
        (self.root / 'broken.zip').write_bytes(b'bad')
        self.run_cli('recover', 1, 'broken.zip', fail='ZIP')
        self.assertEqual((site / 'index.html').read_bytes(), b'damaged')
        result = self.run_cli('recover', 1, 'r1.zip')
        self.assertEqual((Path(result['quarantine']) / 'index.html').read_bytes(), b'damaged')
        self.assertEqual((site / 'index.html').read_bytes(), original)
        self.assertEqual(self.run_cli('history'), history)
        self.assertEqual(self.run_cli('recover', 1, 'r1.zip')['status'], 'already intact')
        site.rename(self.root / 'removed-frozen-site')
        self.assertIsNone(self.run_cli('recover', 1, 'r1.zip')['quarantine'])
        self.assertEqual(self.run_cli('preview', 1)['digest'], first['digest'])
        self.run_cli('bundle', 1, 'recovered.zip')
        self.assertEqual((self.root / 'r1.zip').read_bytes(), (self.root / 'recovered.zip').read_bytes())

    def test_zero_baseline_and_output_collision(self):
        rev = self.run_cli('stage')
        self.approve(rev)
        exported = self.run_cli('evidence', 1, 'first.json')
        self.run_cli('evidence', 1, 'first.json', fail='exist')
        verified = self.run_cli('verify', 'first.json', 'r1.zip', '--expected-id', exported['receipt_sha256'],
                                script='publication_evidence.py')
        self.assertIsNone(verified['verified_baseline'])
        self.assertGreater(verified['verified_changes']['added'], 0)


if __name__ == '__main__':
    unittest.main()
