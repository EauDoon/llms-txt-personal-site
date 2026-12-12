"""Operator acceptance using fresh CLI processes and a synthetic fork."""
import concurrent.futures
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import publication

ARTICLE = """<!--
status: draft
title: Field notes
desc: A summary of these notes.
about: Research
updated: 2026-01-01
-->
# Field notes

The published article has a substantive first paragraph.
"""


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        for name in ('template', 'scripts'):
            shutil.copytree(ROOT / name, self.repo / name, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(ROOT / 'site.config.example.json', self.repo / 'site.config.json')
        self.source = self.repo / 'template/writing/field-notes.md'
        self.source.write_text(ARTICLE, encoding='utf-8')
        self.hidden = self.repo / 'template/writing/private-note.md'
        self.hidden.write_text(ARTICLE.replace('Field notes', 'Private notes').replace(
            'substantive first paragraph', 'private-draft-sentinel'), encoding='utf-8')

    def cli(self, *args, script='publication.py', error=None):
        result = subprocess.run([sys.executable, str(self.repo / 'scripts' / script), *map(str, args)],
                                cwd=self.repo, capture_output=True, text=True, encoding='utf-8', timeout=45)
        if error is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout) if script == 'publication.py' or args[0] == 'list' else result.stdout

    def decide(self, candidate, decision, **kwargs):
        return self.cli('decide', candidate['revision'], decision, '--digest', candidate['digest'],
                        '--reviewer', 'operator', '--reason', 'Private review evidence marker', **kwargs)

    def test_review_publish_verify_recover_then_withdraw(self):
        first = self.cli('stage', '--promote', 'field-notes')
        self.assertEqual(self.source.read_text(encoding='utf-8'), ARTICLE)
        self.assertFalse((self.repo / 'site').exists())
        self.assertTrue(self.cli('stage')['reused'])
        preview = self.cli('preview', 1)
        self.assertEqual(preview['selection'], {'field-notes': 'published'})
        directory = Path(preview['directory'])
        self.assertTrue((directory / 'writing/field-notes.html').is_file())
        self.assertFalse((directory / 'writing/private-note.md').exists())
        self.cli('bundle', 1, 'early.zip', error='requires operator approval')
        self.decide(first, 'request-changes')
        self.cli('bundle', 1, 'early.zip', error='requires operator approval')
        self.decide(first, 'approve')
        self.cli('bundle', 1, 'first.zip')
        self.cli('bundle', 1, 'repeat.zip')
        self.assertEqual((self.repo / 'first.zip').read_bytes(), (self.repo / 'repeat.zip').read_bytes())
        with zipfile.ZipFile(self.repo / 'first.zip') as archive:
            for entry in archive.namelist():
                data = archive.read(entry)
                self.assertNotIn(b'private-draft-sentinel', data)
                self.assertNotIn(b'Private review evidence marker', data)
        self.cli('restore', 'first.zip', 'recovered', '--expected-id', first['digest'],
                 script='publication_bundle.py')
        self.assertEqual((self.repo / 'recovered/writing/field-notes.html').read_bytes(),
                         (directory / 'writing/field-notes.html').read_bytes())
        self.source.write_text(ARTICLE + '\nEdited public text.', encoding='utf-8')
        self.cli('bundle', 1, 'stale.zip', error='public inputs changed')
        self.assertFalse((self.repo / 'stale.zip').exists())
        second = self.cli('stage')
        self.decide(first, 'approve', error='superseded')
        self.assertNotEqual(first['digest'], second['digest'])
        third = self.cli('stage', '--withdraw', 'field-notes')
        diff = self.cli('diff', third['revision'], '--against', 1)
        self.assertIn('writing/field-notes.html', [row['path'] for row in diff['removed']])
        history = self.cli('history')['revisions']
        self.assertEqual(history[0]['decisions'][-1]['reviewer'], 'operator')
        self.assertEqual([r['superseded'] for r in history], [True, True, False])
        self.assertTrue(Path(self.cli('preview', 1)['homepage']).is_file())
        self.assertEqual(self.cli('stage', '--reset', 'field-notes')['revision'], 4)
        self.assertEqual(self.cli('preview', 4)['selection'], {})

    def test_rejected_stage_and_tamper_preserve_review_state(self):
        base = self.cli('stage')
        self.cli('stage', '--promote', '../field-notes', error='invalid article slug')
        self.cli('stage', '--promote', 'field-notes', '--withdraw', 'field-notes', error='conflicting')
        self.source.write_text(ARTICLE.replace('about: Research', ''), encoding='utf-8')
        self.cli('stage', '--promote', 'field-notes', error='add about metadata')
        self.assertEqual(len(self.cli('history')['revisions']), 1)
        self.decide(dict(base, digest='0' * 64), 'approve', error='digest does not match')
        self.decide(base, 'approve')
        self.cli('bundle', 1, 'template/accident.zip', error='away from repository')
        directory = Path(self.cli('preview', 1)['directory'])
        (directory / 'index.html').write_bytes(b'substituted bytes')
        self.cli('bundle', 1, 'changed.zip', error='candidate files changed')
        self.assertFalse((self.repo / 'changed.zip').exists())

    def test_writer_finishes_between_journal_listing_and_inspection(self):
        first = self.cli('stage')
        local = self.repo / publication.LOCAL
        journal = local / 'history.sqlite3-journal'
        glob = Path.glob
        with contextlib.closing(sqlite3.connect(local / 'history.sqlite3')) as writer:
            writer.execute('PRAGMA journal_mode=DELETE')
            writer.execute("UPDATE revisions SET warnings='pending' WHERE id=1")
            self.assertTrue(journal.is_file())

            def finish_writer(folder, pattern):
                entries = list(glob(folder, pattern))
                if journal in entries:
                    writer.rollback()
                return iter(entries)

            with patch.object(Path, 'glob', finish_writer):
                with publication.session(self.repo) as (reader, _):
                    self.assertFalse(journal.exists())
                    self.assertEqual(publication.current(reader)['digest'], first['digest'])
        self.assertTrue(self.cli('stage')['reused'])
        self.assertEqual(len(self.cli('history')['revisions']), 1)

    def test_parallel_staging_and_loopback_preview(self):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.cli('stage'), range(2)))
        self.assertEqual([r['revision'] for r in results], [1, 1])
        server = subprocess.Popen([sys.executable, str(self.repo / 'scripts/publication.py'), 'serve', '1'],
                                  cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            url = server.stdout.readline().strip()
            self.assertTrue(url.startswith('http://127.0.0.1:'), url)
            with urllib.request.urlopen(url + 'content-manifest.json', timeout=5) as response:
                self.assertEqual(hashlib.sha256(response.read()).hexdigest(), results[0]['digest'])
            refused = urllib.request.Request(url, headers={'Host': 'untrusted.invalid'})
            with self.assertRaises(urllib.error.HTTPError) as invalid_host:
                urllib.request.urlopen(refused, timeout=5)
            self.assertEqual(invalid_host.exception.code, 403)
            with self.assertRaises(urllib.error.HTTPError) as rejected:
                urllib.request.urlopen(url + '.publication-local/history.sqlite3', timeout=5)
            self.assertEqual(rejected.exception.code, 404)
            self.assertEqual(self.cli('stage')['revision'], 1)
        finally:
            server.terminate()
            server.communicate(timeout=10)

    def test_state_directory_link_is_rejected(self):
        with tempfile.TemporaryDirectory() as outside:
            try:
                os.symlink(outside, self.repo / '.publication-local', target_is_directory=True)
            except OSError:
                self.skipTest('directory symlinks unavailable')
            self.cli('stage', error='real directory')
            self.assertEqual(list(Path(outside).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
