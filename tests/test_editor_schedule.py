"""Run the editorial queue in a clean fictional checkout."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class EditorSchedule(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        shutil.copytree(ROOT / 'scripts', self.repo / 'scripts')
        shutil.copytree(ROOT / 'demo' / 'pages', self.repo / 'template')
        shutil.copyfile(ROOT / 'demo' / 'config.json', self.repo / 'site.config.json')
        self.writing = self.repo / 'template' / 'writing'

    def run_queue(self, *args, code=0):
        result = subprocess.run([sys.executable, '-B', 'scripts/article.py', 'maintenance',
                                 '--as-of', '2026-12-24', '--days', '30', '--ahead', '7', *args],
                                cwd=self.repo, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def test_exact_topic_union_and_errors(self):
        report = json.loads(self.run_queue('--json', '--topic', 'Storm   SURGE').stdout)
        self.assertEqual([r['path'] for r in report['due']], ['writing/surge-forecast.md'])
        self.assertEqual(report['upcoming'], [])
        union = self.run_queue('--json', '--topic', 'Tidal windows', '--topic', 'Storm surge')
        self.assertEqual(json.loads(union.stdout)['matched_articles'], 2)
        self.assertEqual(json.loads(self.run_queue('--topic', 'surge', '--json').stdout)['due'], [])
        self.assertFalse(self.run_queue('--topic', ' ', code=1).stdout)
        (self.writing / 'bad.md').write_text('<!--\nupdated: 2026-02-30\n-->\n# Invalid')
        self.assertIn(b'bad.md', self.run_queue('--topic', 'Storm surge', code=1).stderr)

    def test_calendar_dates_boundaries_and_uids(self):
        data = self.run_queue('--calendar').stdout
        events = data.decode().split('BEGIN:VEVENT\r\n')[1:]
        self.assertEqual(len(events), 3)
        for event, day, file in zip(events, ['20261107', '20261220', '20261231'],
                                    ['surge-forecast', 'tidal-window', 'publish-the-misses']):
            self.assertIn('DTSTART;VALUE=DATE:' + day + '\r\n', event)
            self.assertIn('SUMMARY:Review writing/' + file + '.md\r\n', event)
        filtered = self.run_queue('--calendar', '--topic', 'Storm surge').stdout
        self.assertEqual(filtered.count(b'BEGIN:VEVENT'), 1)
        self.assertIn(events[0].split('\r\n')[0].encode(), filtered)
        self.assertFalse(self.run_queue('--json', '--calendar', code=2).stdout)

    def test_folds_by_bytes_and_explains_unusable_dates(self):
        name = '旅' * 23 + ',notes;1.md'
        for file, meta in [(name, 'updated: 2026-11-24'), ('missing.md', 'about: Test'),
                           ('draft.md', 'status: draft\nupdated: 2026-01-01'),
                           ('later.md', 'updated: 2026-12-25')]:
            (self.writing / file).write_text('<!--\n' + meta + '\n-->\n# Item\n\nBody.', encoding='utf-8')
        p = self.run_queue('--calendar')
        self.assertIn(b'missing.md', p.stderr)
        self.assertIn(b'later.md', p.stderr)
        for name in [b'draft.md', b'missing.md', b'later.md']:
            self.assertNotIn(name, p.stdout)
        for line in p.stdout.split(b'\r\n'):
            self.assertLessEqual(len(line), 75)
            line.decode('utf-8')
        self.assertIn('旅' * 23 + r'\,notes\;1.md', p.stdout.replace(b'\r\n ', b'').decode())
