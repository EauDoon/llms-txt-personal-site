"""A reviewer can read a verified packet before the operator authorizes a release."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class ReviewDossierTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.operator = root / 'operator'
        self.recipient = root / 'recipient'
        for work in (self.operator, self.recipient):
            work.mkdir()
            shutil.copytree(ROOT / 'scripts', work / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(ROOT / 'template', self.operator / 'template')
        shutil.copyfile(ROOT / 'site.config.example.json', self.operator / 'site.config.json')

    def cli(self, *args, reader=False, fail=False):
        work = self.recipient if reader else self.operator
        tool = 'publication_evidence.py' if reader else 'publication.py'
        # Only the scripts copied for this participant are importable.
        result = subprocess.run(
            [sys.executable, '-B', str(work / 'scripts' / tool), *map(str, args)],
            cwd=work, env=dict(os.environ, PYTHONPATH='', PYTHONIOENCODING='utf-8'),
            capture_output=True, text=True, encoding='utf-8', timeout=60,
        )
        if fail:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertNotIn('Traceback', result.stderr)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_unapproved_packet_offline_reader_and_separate_release_gate(self):
        first = json.loads(self.cli('stage'))
        old_text = 'The desk delivers a weekly review.'
        new_text = 'The desk delivers a daily review.'
        source = self.operator / 'template' / 'about.md'
        baseline = source.read_text(encoding='utf-8') + '\n' + old_text + '\n'
        source.write_text(baseline, encoding='utf-8')
        base = json.loads(self.cli('stage'))
        self.assertNotEqual(base['digest'], first['digest'])
        source.write_text(baseline.replace(old_text, new_text), encoding='utf-8')
        private = self.operator / 'template' / 'writing' / 'unshared-draft-marker.md'
        private.write_text('<!--\nstatus: draft\n-->\n# Private\nPRIVATE_DRAFT_CONTENT', encoding='utf-8')
        candidate = json.loads(self.cli('stage'))
        decision = ('--digest', candidate['digest'], '--reviewer', 'PRIVATE_REVIEWER',
                    '--reason', 'PRIVATE_DECISION_NOTE')
        self.cli('decide', candidate['revision'], 'request-changes', *decision)
        self.assertIn('approval', self.cli('bundle', candidate['revision'], 'site.zip', fail=True))
        self.assertFalse((self.operator / 'site.zip').exists())

        name = 'review-only.json'
        args = ('dossier', candidate['revision'], name, '--against', base['revision'], '--path', 'about.md')
        exported = json.loads(self.cli(*args))
        packet = self.operator / name
        original = packet.read_bytes()
        digest = hashlib.sha256(original).hexdigest()
        self.assertEqual(exported['receipt_sha256'], digest)
        parsed = json.loads(original)
        for sentinel in ('PRIVATE_DRAFT_CONTENT', 'unshared-draft-marker', 'PRIVATE_REVIEWER',
                         'PRIVATE_DECISION_NOTE', str(self.operator)):
            self.assertNotIn(sentinel, json.dumps(parsed, ensure_ascii=False))
        self.cli(*args, fail=True)
        self.assertEqual(packet.read_bytes(), original)
        self.assertIn('approval', self.cli('bundle', candidate['revision'], 'site.zip', fail=True))

        delivered = self.recipient / name
        shutil.copyfile(packet, delivered)
        self.assertEqual({p.name for p in self.recipient.iterdir()}, {'scripts', name})
        reader_args = ('read', name, '--expected-id', digest)
        report = json.loads(self.cli(*reader_args, '--json', reader=True))
        self.assertTrue({'format', 'receipt', 'review_text', 'focus'} <= report.keys())
        self.assertEqual(report['receipt']['baseline']['manifest_sha256'], base['digest'])
        self.assertEqual(report['receipt']['candidate']['manifest_sha256'], candidate['digest'])
        self.assertEqual(report['focus'], 'about.md')
        for words in (old_text, new_text):
            self.assertIn(words, report['review_text'])
            self.assertIn(words, self.cli(*reader_args, reader=True))
        self.assertEqual({p.name for p in self.recipient.iterdir()}, {'scripts', name})
        delivered.write_bytes(original + b' ')
        self.assertRegex(self.cli(*reader_args, reader=True, fail=True), r'(?i)sha-256|digest|hash')
        self.cli('decide', candidate['revision'], 'approve', *decision)
        self.cli('bundle', candidate['revision'], 'site.zip')
        with zipfile.ZipFile(self.operator / 'site.zip') as release:
            self.assertIn(new_text.encode(), release.read('about.md'))
            self.assertNotIn(name, release.namelist())
            for member in release.namelist():
                data = release.read(member)
                for marker in (b'PRIVATE_REVIEWER', b'PRIVATE_DECISION_NOTE', b'PRIVATE_DRAFT_CONTENT'):
                    self.assertNotIn(marker, data)

    def test_recipient_prints_public_control_text_safely(self):
        self.cli('stage')
        source = self.operator / 'template' / 'about.md'
        with source.open('a', encoding='utf-8') as stream:
            stream.write('\nChanged wording with marker\u202eXYZ\x1b-end.\n')
        candidate = json.loads(self.cli('stage'))
        name = 'control.json'
        exported = json.loads(self.cli('dossier', candidate['revision'], name, '--path', 'about.md'))
        shutil.copyfile(self.operator / name, self.recipient / name)
        args = ('read', name, '--expected-id', exported['receipt_sha256'])
        readable = self.cli(*args, reader=True)
        self.assertIn('Changed wording with marker', readable)
        self.assertIn('XYZ', readable)
        self.assertNotIn('\u202e', readable)
        self.assertNotIn('\x1b', readable)

    def test_over_limit_packet_rejected_even_with_matching_expected_digest(self):
        data = b'{}' + b' ' * (2 * 1024 * 1024)
        packet = self.recipient / 'large.json'
        packet.write_bytes(data)
        msg = self.cli('read', packet.name, '--expected-id', hashlib.sha256(data).hexdigest(),
                       '--json', reader=True, fail=True)
        self.assertRegex(msg, r'(?i)size|limit|large|budget')


if __name__ == '__main__':
    unittest.main()
