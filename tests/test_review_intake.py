"""Real operator/recipient round trips across the private and portable boundaries."""
import concurrent.futures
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


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.author = Path(temp.name) / 'author'
        self.reader = Path(temp.name) / 'offline-reviewer'
        for actor in (self.author, self.reader):
            (actor / 'scripts').parent.mkdir()
            shutil.copytree(ROOT / 'scripts', actor / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(ROOT / 'template', self.author / 'template')
        shutil.copyfile(ROOT / 'site.config.example.json', self.author / 'site.config.json')
        self.source = self.author / 'template/about.md'
        self.source.write_text(self.source.read_text(encoding='utf-8') + '\nAn annual synthetic report.\n', encoding='utf-8')
        self.first = self.cli('stage')
        self.source.write_text(self.source.read_text(encoding='utf-8').replace('annual synthetic', 'weekly synthetic'), encoding='utf-8')
        self.rev = self.cli('stage')
        self.reason = 'private disposition marker'
        self.message = 'private returned finding marker'
        self.index = 0

    def cli(self, *args, reader=False, fail=None):
        actor = self.reader if reader else self.author
        script = 'review_reply.py' if reader else 'publication.py'
        result = subprocess.run([sys.executable, str(actor / 'scripts' / script), *map(str, args)], cwd=actor,
                                capture_output=True, text=True, encoding='utf-8', timeout=60,
                                env=dict(os.environ, PYTHONIOENCODING='utf-8'))
        if fail is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(fail, result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def request(self, *args):
        self.index += 1
        name = f'dossier-{self.index}.json'
        output = self.cli('dossier', 2, name, '--replyable', '--path', 'about.md', *args)
        shutil.copyfile(self.author / name, self.reader / name)
        return name, output['receipt_sha256']

    def compose(self, dossier, mode='blocking', message=None, output='response.json'):
        name, request = dossier
        anchors = self.cli('anchors', name, '--expected-id', request, reader=True)['anchors']
        target = next(a for a in anchors if a['side'] == 'after')
        options = ['--no-findings'] if mode is None else ['--finding', target['id'], mode, message or self.message]
        data = self.cli('compose', name, output, '--expected-id', request, *options, reader=True)
        shutil.copyfile(self.reader / output, self.author / output)
        return output, data['response_sha256']

    def ingest(self, dossier, reply, fail=None):
        name, checksum = reply
        return self.cli('ingest', 2, name, '--request', dossier[1], '--expected-id', checksum, fail=fail)

    def decision(self, rev, decision='approve', fail=None):
        return self.cli('decide', rev['revision'], decision, '--digest', rev['digest'], '--reviewer', 'operator',
                        '--reason', 'checked synthetic source', fail=fail)

    def test_blocking_closure_historical_resolution_and_exact_retries(self):
        dossier = self.request()
        response = self.compose(dossier)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            receipts = list(pool.map(lambda _: self.ingest(dossier, response), (1, 2)))
        self.assertEqual({r['status'] for r in receipts}, {'already received', 'received'})
        report = self.cli('feedback', 2)
        finding = report['requests'][0]['findings'][0]
        self.assertEqual(finding['anchor']['path'], 'about.md')
        self.assertEqual(finding['anchor']['side'], 'after')
        self.assertEqual(len(report['open_blockers']), 1)
        self.decision(self.rev, fail='blocking finding')
        self.source.write_text(self.source.read_text(encoding='utf-8').replace('weekly synthetic', 'monthly synthetic'),
                               encoding='utf-8')
        third = self.cli('stage')
        self.decision(third, fail='blocking finding')
        args = ('resolve', 2, finding['id'], 'addressed', '--on', 3, '--operator', 'private resolver', '--reason', self.reason)
        self.cli(*args, '--digest', self.rev['digest'], fail='digest does not match')
        self.assertEqual(self.cli(*args, '--digest', third['digest'])['status'], 'resolved')
        self.assertEqual(self.cli(*args, '--digest', third['digest'])['status'], 'already resolved')
        self.assertEqual(self.ingest(dossier, response)['status'], 'already received')
        self.assertEqual(self.cli('feedback', 3)['open_blockers'], [])
        self.cli('bundle', 3, 'early.zip', fail='requires operator approval')
        self.decision(third)
        self.cli('bundle', 3, 'final.zip')
        self.cli('evidence', 3, 'final.json')
        self.cli('dossier', 3, 'ordinary.json')
        with zipfile.ZipFile(self.author / 'final.zip') as archive:
            texts = [archive.read(entry) for entry in archive.namelist()]
        texts += [(self.author / filename).read_bytes() for filename in ('final.json', 'ordinary.json')]
        for data in texts:
            for private in (self.reason, self.message, 'private resolver'):
                self.assertNotIn(private.encode(), data)

    def test_replacement_supersession_and_closed_decisions(self):
        first = self.request()
        late = self.compose(first)
        second = self.request('--replaces', first[1])
        self.ingest(first, late, fail='replaced')
        self.ingest(second, late, fail='does not match')
        no_issues = self.compose(second, mode=None, output='empty.json')
        self.decision(self.rev, 'request-changes')
        self.ingest(second, no_issues, fail='decision changed')
        third = self.request()
        stale = self.compose(third, mode='note', output='stale.json')
        self.source.write_text(self.source.read_text(encoding='utf-8') + '\nAnother revision.\n', encoding='utf-8')
        self.cli('stage')
        self.ingest(third, stale, fail='superseded')
        self.assertEqual(self.cli('feedback', 2)['open_blockers'], [])

    def test_bad_input_then_recover_without_consuming_request(self):
        dossier = self.request()
        response = self.compose(dossier)
        original = (self.author / response[0]).read_bytes()
        packet = json.loads(original)
        packet['findings'][0]['anchor_id'] = '0' * 64
        wrong = json.dumps(packet).encode()
        (self.author / 'bad.json').write_bytes(wrong)
        self.ingest(dossier, ('bad.json', hashlib.sha256(wrong).hexdigest()), fail='outside the issued dossier')
        self.ingest(dossier, ('bad.json', response[1]), fail='SHA-256 differs')
        site = Path(self.cli('preview', 2)['directory'])
        good = (site / 'about.md').read_bytes()
        (site / 'about.md').write_bytes(b'altered')
        self.ingest(dossier, response, fail='candidate files changed')
        (site / 'about.md').write_bytes(good)
        self.assertEqual(self.ingest(dossier, response)['status'], 'received')
        other = self.compose(dossier, mode=None, output='second.json')
        self.ingest(dossier, other, fail='already answered')
        self.assertEqual(len(self.cli('feedback', 2)['requests'][0]['findings']), 1)

    def test_empty_response_cannot_approve_or_mutate_other_request(self):
        a, b = self.request(), self.request()
        self.assertNotEqual(a[1], b[1])
        response = self.compose(a, mode=None)
        self.ingest(b, response, fail='does not match')
        self.assertEqual(self.ingest(a, response)['findings'], [])
        self.cli('bundle', 2, 'early.zip', fail='requires operator approval')
        self.assertEqual(self.cli('feedback', 2)['requests'][1]['state'], 'open')
        self.decision(self.rev)
        self.assertEqual(self.cli('feedback', 2)['requests'][1]['state'], 'decision changed')


if __name__ == '__main__':
    unittest.main()
