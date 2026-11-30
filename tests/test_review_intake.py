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

    def test_correction_evidence_and_separate_judgment_across_reversions(self):
        dossier = self.request()
        response = self.compose(dossier)
        fid = self.ingest(dossier, response)['findings'][0]
        anchor = self.cli('feedback', 2)['requests'][0]['findings'][0]['anchor']
        line = str(anchor['end'])
        chosen = ('--lines', line + ':' + line, '--quote', 'weekly')
        def compare(rev):
            return self.cli('correction', 2, fid, '--on', rev['revision'], '--digest', rev['digest'], *chosen)
        def close(rev, proof, fail=None):
            return self.cli('resolve', 2, fid, 'corrected', '--on', rev['revision'], '--digest', rev['digest'],
                            *chosen, '--proof', proof, '--operator', 'private proof operator', '--reason', self.reason,
                            fail=fail)
        self.assertEqual(compare(self.rev)['status'], 'retained')
        close(self.rev, '0' * 64, fail='no verified substitution')
        source = self.source.read_text(encoding='utf-8')
        # Use a valid Markdown location for unrelated wording to preserve the site's heading.
        self.source.write_text(source + '\nA separate change.\n',
                               encoding='utf-8')
        unrelated = self.cli('stage')
        self.assertEqual(compare(unrelated)['status'], 'retained')
        self.source.write_text(source.replace('weekly synthetic', 'monthly synthetic') + '\nArchive: weekly.\n',
                               encoding='utf-8')
        relocated = self.cli('stage')
        self.assertEqual(compare(relocated)['status'], 'retained')
        self.source.write_text(source.replace('weekly synthetic', 'monthly synthetic'), encoding='utf-8')
        changed = self.cli('stage')
        evidence = compare(changed)
        self.assertEqual(evidence['status'], 'substituted')
        self.assertIn('monthly', ' '.join(evidence['after']['lines']))
        self.assertEqual(compare(changed), evidence)
        close(changed, '0' * 64, fail='exact proof')
        self.decision(changed, fail='blocking finding')
        closed = close(changed, evidence['proof_sha256'])
        self.assertEqual(closed['basis'], 'verified_text_substitution')
        self.assertEqual(close(changed, evidence['proof_sha256'])['status'], 'already resolved')
        history = self.cli('feedback', 2)['requests'][0]['findings'][0]['disposition']
        self.assertEqual(history['evidence'], evidence)
        self.cli('bundle', changed['revision'], 'early.zip', fail='requires operator approval')
        self.assertEqual(self.decision(changed)['finding_evidence']['substitutions_on_current_file_bytes'], 1)
        self.assertEqual(self.cli('bundle', changed['revision'], 'corrected.zip')['finding_evidence']['historical_substitutions_only'], 0)
        # Unrelated page changes preserve the same file proof, a reverted file cannot inherit it.
        faq = self.author / 'template/faq.md'
        faq.write_text(faq.read_text(encoding='utf-8') + '\nA different topic.\n', encoding='utf-8')
        another = self.cli('stage')
        self.assertEqual(self.decision(another)['finding_evidence']['substitutions_on_current_file_bytes'], 1)
        self.source.write_text(source, encoding='utf-8')
        reverted = self.cli('stage')
        self.assertEqual(compare(reverted)['status'], 'retained')
        self.cli('bundle', reverted['revision'], 'too-early.zip', fail='requires operator approval')
        summary = self.decision(reverted)['finding_evidence']
        self.assertEqual(summary, {'substitutions_on_current_file_bytes': 0, 'historical_substitutions_only': 1,
                                   'operator_judgments': 0})
        self.assertEqual(self.cli('bundle', reverted['revision'], 'reverted.zip')['finding_evidence'], summary)
        self.assertEqual(compare(changed), history['evidence'])
        self.assertEqual(self.cli('feedback', 2)['requests'][0]['findings'][0]['disposition'], history)
        with zipfile.ZipFile(self.author / 'corrected.zip') as archive:
            for name in archive.namelist():
                data = archive.read(name)
                self.assertNotIn(self.reason.encode(), data)
                self.assertNotIn(evidence['proof_sha256'].encode(), data)

    def test_judgment_has_an_explicit_basis_without_claiming_a_substitution(self):
        dossier = self.request()
        fid = self.ingest(dossier, self.compose(dossier))['findings'][0]
        result = self.cli('resolve', 2, fid, 'addressed', '--on', 2, '--digest', self.rev['digest'],
                          '--operator', 'fact checker', '--reason', 'Confirmed against source. No copy edit needed.')
        self.assertEqual(result['basis'], 'operator_judgment')
        decision = self.decision(self.rev)['finding_evidence']
        self.assertEqual(decision['operator_judgments'], 1)
        self.assertEqual(decision['substitutions_on_current_file_bytes'], 0)
        self.assertEqual(self.cli('bundle', 2, 'confirmed.zip')['finding_evidence'], decision)
        self.assertEqual(self.cli('feedback', 2)['requests'][0]['findings'][0]['disposition']['basis'], 'operator_judgment')


if __name__ == '__main__':
    unittest.main()
