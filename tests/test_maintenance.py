"""Editorial work queues use reader text and explicit dates."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from article import maintenance


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.template = Path(work.name)
        self.folder = self.template / 'writing'
        self.folder.mkdir()

    def put(self, name, body, fields=''):
        (self.folder / (name + '.md')).write_text(
            '<!--\n' + fields + '\n-->\n# ' + name + '\n\n' + body, encoding='utf-8')

    def report(self, days=30):
        return maintenance(self.template, {'LAST_UPDATED': '2020-01-01'}, '2024-03-30', days)

    def test_published_review_queue(self):
        self.put('edge', 'Due', 'updated: 2024-02-29')
        self.put('fresh', 'Recent', 'updated: 2024-03-01')
        self.put('future', 'Next', 'updated: 2024-04-01')
        self.put('missing', 'No date')
        self.put('draft', 'Writing', 'status: draft')
        report = self.report()
        self.assertEqual(report['due'], [{'path': 'writing/edge.md', 'updated': '2024-02-29', 'age_days': 30}])
        self.assertEqual(report['undated'], ['writing/missing.md'])
        self.assertEqual(report['future'], ['writing/future.md'])
        with self.assertRaises(ValueError):
            self.report(0)
        self.put('invalid', 'Mistake', 'updated: 2024-02-30')
        with self.assertRaisesRegex(ValueError, 'invalid.md'):
            self.report()

    def test_match_rendered_bodies_across_statuses(self):
        self.put('copy', '**Cafe\u0301** and   tea.', 'status: draft')
        self.put('original', 'CAFÉ and tea.')
        self.put('different', 'Café and tea. More.')
        self.put('empty', '')
        self.put('heading', '## Subtitle')
        self.assertEqual(self.report()['matching_bodies'], [['writing/copy.md', 'writing/original.md']])

    def test_lookahead_includes_last_day_and_excludes_overdue_and_future_dates(self):
        for name, stamp in [('old', '2024-02-29'), ('last', '2024-03-02'), ('soon', '2024-03-01'),
                            ('later', '2024-03-03'), ('future', '2024-04-01')]:
            self.put(name, name, 'updated: ' + stamp)
        self.put('draft', 'Draft', 'status: draft\nupdated: 2024-03-02')
        cfg = {'LAST_UPDATED': '2024-03-01'}
        result = maintenance(self.template, cfg, '2024-03-30', 30, 2)
        self.assertEqual(result['upcoming'], [{'path': 'writing/soon.md', 'due_on': '2024-03-31'},
                                              {'path': 'writing/last.md', 'due_on': '2024-04-01'}])
        self.assertNotIn('upcoming', self.report())
        for ahead in (0, -1, 10**12):
            with self.assertRaisesRegex(ValueError, 'ahead'):
                maintenance(self.template, cfg, '2024-03-30', 30, ahead)
